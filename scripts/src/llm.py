"""One way to ask the model for structured JSON, check it, and log every attempt.

    reply = ask(
        paper_id, item="refs_01", step="references", prompt_stage="references",
        payload=text, schema=RefsReply, check=check_refs,
        model=model, thinking="low",
    )

* The prompt (prompts/<stage>/) and the payload are sent as two contents parts.
* The reply must parse into `schema` (pydantic) and pass `check(reply)`, which
  returns a list of problems (empty = accepted).
* A rejected reply is asked for again with the problems appended as a third
  part (`feedback`), so the model corrects itself instead of guessing again.
  Problems starting with "advice:" are only raised once: a reply that keeps
  its choice after seeing that same advice in the feedback is accepted.
* Every attempt — accepted or not — is logged under 00_api_call_logs/ with the
  exact contents sent, the raw response, and the problems found.
"""

from __future__ import annotations

import threading
import time
from typing import Callable

from src.api_logger import (
    ApiLogger,
    finish_reason,
    genai_answer_text,
    genai_request_files,
    genai_response_files,
    genai_usage,
    safe_log,
)
from src.common import paper_dir
from src.config import concurrency, escalation
from src.prompting import assemble

MAX_ATTEMPTS = 4
LEVEL_RANK = {"minimal": 0, "low": 1, "medium": 2, "high": 3}
MAX_OUTPUT_TOKENS = 65536
# Thinking tokens count against max_output_tokens, so the ceiling of a call is the thinking allowance of its
# level plus room for the answer (3x the input, at least 4096). Charged to the ledger while a call is in flight,
# a flat 65536 made a few parallel body_raw calls look like $1 of spend at a real $0.02 each (B1).
THINK_ALLOWANCE = {"minimal": 8000, "low": 12000, "medium": 24000, "high": MAX_OUTPUT_TOKENS}


def default_output_ceiling(level: str, est_input_tokens: int) -> int:
    return min(MAX_OUTPUT_TOKENS, THINK_ALLOWANCE.get(level, 24000) + max(4096, 3 * int(est_input_tokens)))
IMAGE_TOKENS = 1120  # Gemini 3 default media resolution, one image part

_client = None
_loggers: dict[str, ApiLogger] = {}


class ModelFailed(RuntimeError):
    """A call used up its attempts without an acceptable reply."""

    def __init__(self, message: str, *, call_id: str | None = None, no_response: bool = False,
                 reply=None, problems: list[str] | None = None):
        super().__init__(message)
        self.call_id = call_id
        self.no_response = no_response
        self.reply = reply  # the last rejected reply that parsed (None: no usable reply)
        self.problems = list(problems or [])  # that reply's problems


class Truncated(RuntimeError):
    """The first MAX_TOKENS finish of an ask(..., on_truncation='raise') call.

    A sibling of ModelFailed (both RuntimeError), never a subclass, so
    `except ModelFailed` does not catch a cut reply.
    """

    def __init__(self, message: str, *, call_id: str | None = None):
        super().__init__(message)
        self.call_id = call_id


class Degenerate(RuntimeError):
    """A reply repeated a short unit until the output limit.

    Sibling of ModelFailed and Truncated (never a subclass of either).
    """

    def __init__(self, message: str, *, call_id: str | None = None,
                 section: str = "", field: str = "", unit: str = "", repeats: int = 0):
        super().__init__(message)
        self.call_id = call_id
        self.section = section
        self.field = field
        self.unit = unit
        self.repeats = repeats


class _DegenerateHit(dict):
    __getattr__ = dict.__getitem__


_DEGEN_RE = __import__("re").compile(r"(.{4,400}?)\1{19,}", __import__("re").S)
_DEGEN_WINDOW = 16000


def _json_context_before(prefix: str) -> tuple[str, str]:
    """Return (section, field): top-level JSON key and last JSON key opened before len(prefix)."""
    section = ""
    field = ""
    in_str = False
    esc = False
    brace_depth = 0
    str_start = 0
    n = len(prefix)
    i = 0
    while i < n:
        ch = prefix[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
                key_cand = prefix[str_start:i]
                j = i + 1
                while j < n and prefix[j] in " \t\r\n":
                    j += 1
                if j < n and prefix[j] == ":":
                    field = key_cand
                    if brace_depth == 1:
                        section = key_cand
        else:
            if ch == '"':
                in_str = True
                str_start = i + 1
            elif ch == "{":
                brace_depth += 1
            elif ch == "}" and brace_depth > 0:
                brace_depth -= 1
        i += 1
    return section or field, field


def degenerate_loop(text: str | None) -> _DegenerateHit | None:
    """Detect a repetition loop in the last 16,000 chars of `text`."""
    if not text:
        return None
    tail = text[-_DEGEN_WINDOW:]
    for m in _DEGEN_RE.finditer(tail):
        unit = m.group(1)
        if len(tail) - m.end() <= len(unit):
            repeats = len(m.group(0)) // len(unit)
            loop_start = len(text) - len(tail) + m.start()
            section, field = _json_context_before(text[:loop_start])
            return _DegenerateHit(unit=unit, repeats=repeats, field=field, section=section)
    return None


_client_lock = threading.Lock()


class Limiter:
    """Caps model calls in flight across every thread of this process
    (config.json concurrency.max_workers). A rate-limit reply halves the cap;
    each later success raises it by one, back up to the maximum."""

    def __init__(self, maximum: int):
        self.maximum = self.limit = max(1, maximum)
        self.active = 0
        self.cond = threading.Condition()

    def __enter__(self):
        with self.cond:
            while self.active >= self.limit:
                self.cond.wait()
            self.active += 1
        return self

    def __exit__(self, *exc):
        with self.cond:
            self.active -= 1
            self.cond.notify_all()

    def throttled(self) -> None:
        with self.cond:
            self.limit = max(1, self.limit // 2)

    def recovered(self) -> None:
        with self.cond:
            if self.limit < self.maximum:
                self.limit += 1
                self.cond.notify_all()


_CONC = concurrency()
LIMITER = Limiter(_CONC["max_workers"])



def lower_thinking(level: str) -> str:
    """The next lower thinking level ("low" stays "low")."""
    rank = LEVEL_RANK.get(level)
    if rank is None:
        return level
    below = [(r, name) for name, r in LEVEL_RANK.items() if r < rank and r > 0]
    return max(below)[1] if below else level

TRANSIENT_API_RE = __import__("re").compile(
    r"\b(429|500|502|503|504)\b|RESOURCE_EXHAUSTED|UNAVAILABLE|DEADLINE_EXCEEDED|"
    r"rate limit|quota|timed? ?out|ConnectionError|ServerError|TimeoutError|Temporary failure",
    __import__("re").I,
)


def is_rate_limited(error: BaseException) -> bool:
    text = f"{type(error).__name__} {error}"
    return "429" in text or "RESOURCE_EXHAUSTED" in text or "rate limit" in text.lower()


def is_transient_api_error(error: BaseException) -> bool:
    if isinstance(error, (TimeoutError, ConnectionError)):
        return True
    text = f"{type(error).__name__} {error}"
    return bool(TRANSIENT_API_RE.search(text))


def backoff_seconds(retry: int, base: float, cap: float) -> float:
    """Exponential backoff with full jitter: uniform(0, min(cap, base * 2**retry)), never below base/2."""
    import random  # noqa: PLC0415
    return max(base / 2, random.uniform(0, min(cap, base * (2 ** retry))))


class ModelBlocked(RuntimeError):
    """A model call was refused before anything was sent (no-model mode, or a model prices.json cannot price)."""


class BudgetStop(ModelBlocked):
    """The call was refused before sending because it cannot be priced (model or date missing in prices.json). Not a spending cap: the tool has none."""


def _blocked_exit(exc_type, exc, tb, _default=__import__("sys").excepthook):
    """A stage stopped by the no-model switch or an unpriced model ends with one clear line and
    exit code 3 (pipeline.py reads it as "stopped by a guard", not a crash)."""
    import sys  # noqa: PLC0415
    if issubclass(exc_type, ModelBlocked):
        kind = "UNPRICED MODEL" if issubclass(exc_type, BudgetStop) else "MODEL BLOCKED"
        print(f"{kind}: {exc}", file=sys.stderr, flush=True)
        sys.exit(3)
    _default(exc_type, exc, tb)


__import__("sys").excepthook = _blocked_exit


def model_blocked_reason() -> str | None:
    """Why a model call must not be made now, or None.

    LATEX_JATS_NO_MODEL=1 (set by `pipeline.py --no-model` for every stage, or by hand)
    refuses every model call: nothing is sent and nothing is paid."""
    import os  # noqa: PLC0415
    if os.environ.get("LATEX_JATS_NO_MODEL", "").strip() not in ("", "0"):
        return "model calls are switched off (LATEX_JATS_NO_MODEL=1 / --no-model)"
    return None


def generate(model: str, contents: list, config, report=None):
    """One model call through the shared limiter; rate-limit and transient 5xx/timeout replies
    are retried with jittered backoff (not counted as a rejected attempt)."""
    reason = model_blocked_reason()
    if reason:  # last line of defence: never reaches the network
        raise ModelBlocked(reason)
    for retry in range(_CONC["retries"] + 1):
        try:
            with LIMITER:
                response = client().models.generate_content(model=model, contents=contents, config=config)
            LIMITER.recovered()
            return response
        except Exception as error:  # noqa: BLE001
            if not is_transient_api_error(error) or retry >= _CONC["retries"]:
                raise
            if is_rate_limited(error):
                LIMITER.throttled()
            wait = backoff_seconds(retry, _CONC["base"], _CONC["cap"])
            if report:
                kind = "rate limited" if is_rate_limited(error) else f"transient API error ({type(error).__name__})"
                report(f"  {kind}; concurrency now {LIMITER.limit}, retry in {wait:.0f}s")
            time.sleep(wait)
    raise RuntimeError("unreachable")


def client():
    """One shared client, created under a lock: two threads creating their own
    let one be garbage-collected mid-call ("client has been closed")."""
    global _client
    with _client_lock:
        if _client is None:
            import os

            from google import genai  # imported late: deterministic stages never need it

            # Same key the SDK would pick (GOOGLE_API_KEY first). The other is hidden
            # from the SDK in this process only, so it stops printing
            # "Both GOOGLE_API_KEY and GEMINI_API_KEY are set" on every run.
            key = os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY")
            if os.environ.get("GOOGLE_API_KEY"):
                os.environ.pop("GEMINI_API_KEY", None)
            _client = genai.Client(api_key=key)
    return _client


def logger_for(paper_id: str) -> ApiLogger:
    if paper_id not in _loggers:
        _loggers[paper_id] = ApiLogger(paper_dir(paper_id))
    return _loggers[paper_id]


def replay(paper_id: str, step: str, payload_sha: str, prompt_text: str, schema, check,
           payload: str | None = None, renumber=None, adapt=None, reuse_rejected: bool = False,
           model: str | None = None):
    """The accepted reply of an earlier call with the same step, model, prompt and payload, if
    today's checks still accept it (newest first); else None. Source: 00_api_call_logs (kept by
    pipeline.py unless --update), so a rerun of an unchanged paper costs nothing. `model` (when
    given) must equal the logged model: a reply of another model is never reused (every log the
    ApiLogger writes names its model; a hand-made log without the field is not filtered).

    `renumber` (a regex of generated ids, with `payload`): an earlier request that differs only by
    a consistent renaming of those ids is also reused, with the same renaming applied to its reply.
    2005.14165: one duplicated table removed upstream shifted every later tab/fig id by one, so
    no validate block matched byte for byte although each one was the same XML. The reply still
    has to pass today's check (text, formulas and ids of the new block).

    `adapt(old_payload, new_payload, reply_text)` (with `payload`): a caller-specific way to carry
    an earlier reply over to a request that differs from it in a known, harmless way (validate.py:
    the same block with other float labels); it returns the adapted reply text or None.

    `reuse_rejected`: a reply that was rejected then (same step, prompt and payload) is reused too
    when today's checks accept it: the checks were wrong, not the reply (2610.36326 front: a reply
    rejected for an ORCID list naming the authors twice). Accepted replies are still preferred.

    The prompt must match whenever the payload hash matches exactly; only a request carried over
    by `renumber`/`adapt` (a different payload) tolerates prompt-template drift (FIX-10)."""
    import json  # noqa: PLC0415
    logs = paper_dir(paper_id) / "00_api_call_logs"
    if not logs.is_dir():
        return None
    dirs = sorted((d for d in logs.iterdir() if d.name.endswith("_" + step) and d.is_dir()), reverse=True)
    if reuse_rejected:  # newest accepted first, then newest rejected
        status = {}
        for d in dirs:
            try:
                status[d] = json.loads((d / "call.json").read_text(encoding="utf-8")).get("status")
            except Exception:  # noqa: BLE001
                status[d] = None
        dirs = [d for d in dirs if status[d] == "success"] + [d for d in dirs if status[d] == "error"]
    for d in dirs:
        try:
            call = json.loads((d / "call.json").read_text(encoding="utf-8"))
            if call.get("status") != "success" and not (reuse_rejected and call.get("status") == "error"):
                continue
            if model is not None and call.get("model", model) != model:  # (a log without "model" predates the field)
                continue
            # the logger ends each text file with one newline
            # Prompt-template drift (e.g. front core.md wording) must not block a
            # caller-supplied adapt/renumber that rebuilds the payload match (FIX-10);
            # an identical payload with another prompt is another request.
            if (d / "contents_01_prompt.txt").read_text(encoding="utf-8").rstrip("\n") != prompt_text.rstrip("\n"):
                if (adapt is None and renumber is None) or call.get("payload_sha256") == payload_sha:
                    continue
            reply = (d / "response_text.txt").read_text(encoding="utf-8")
            if call.get("payload_sha256") != payload_sha:
                if payload is None or (renumber is None and adapt is None):
                    continue
                old = (d / "contents_02_text.txt").read_text(encoding="utf-8").rstrip("\n")
                mapping = id_mapping(old, payload.rstrip("\n"), renumber) if renumber is not None else None
                if mapping is not None:
                    reply = renumber.sub(lambda m: mapping.get(m.group(0), m.group(0)), reply)
                else:
                    reply = adapt(old, payload.rstrip("\n"), reply) if adapt is not None else None
                    if reply is None:
                        continue
            result = schema.model_validate_json(reply)
            problems = [p for p in (check(result) or []) if not p.startswith("advice:")]
        except Exception:  # noqa: BLE001 - a partial or old log is simply not reused
            continue
        if not problems:
            REUSED[(paper_id, step)] = {"log": d.name, "status_then": call.get("status")}
            return result
    return None


# (paper_id, step) -> the log folder whose reply the last replay() reused, and whether it was
# accepted or rejected when it was made (front.py records it, status.py reads it as proof)
REUSED: dict[tuple[str, str], dict] = {}


def reused_reply(paper_id: str, step: str) -> dict | None:
    return REUSED.get((paper_id, step))


def max_attempts_allowed() -> int:
    """Attempts per ask(): MAX_ATTEMPTS, or fewer with LATEX_JATS_MAX_ATTEMPTS=n (env only;
    pipeline.py has no flag for it), e.g. 1 for exactly one paid call with no retry."""
    import os  # noqa: PLC0415
    try:
        n = int(os.environ.get("LATEX_JATS_MAX_ATTEMPTS", "") or MAX_ATTEMPTS)
    except ValueError:
        n = MAX_ATTEMPTS
    return max(1, min(MAX_ATTEMPTS, n))


def cumulative_feedback(problems: list[str], earlier: list[str], limit: int = 60) -> str:
    """The feedback for the next attempt: this reply's problems, then those of earlier rejected
    replies that this one no longer shows, so a fix is not undone by the next attempt (2610.36326
    front: each attempt fixed the last one's problem and reintroduced an older one)."""
    text = ("Your previous reply was rejected by the automatic checks. Problems found:\n- "
            + "\n- ".join(problems[:limit]))
    older = [p for p in earlier if p not in problems][:max(0, limit - len(problems))]
    if older:
        text += ("\n\nEarlier replies were also rejected for these problems; your previous reply had fixed "
                 "them, keep them fixed:\n- " + "\n- ".join(older))
    return text + ("\n\nReturn the complete corrected reply (all items, not only the fixed ones), "
                   "following every rule in the instructions.")


def id_mapping(old: str, new: str, pattern) -> dict | None:
    """{old id: new id} when `new` is `old` with the ids matched by `pattern` consistently renamed
    (one to one, same positions, every other character equal); else None."""
    a, b = pattern.findall(old), pattern.findall(new)
    if len(a) != len(b) or pattern.sub("\x00", old) != pattern.sub("\x00", new):
        return None
    fwd: dict = {}
    back: dict = {}
    for x, y in zip(a, b):
        if fwd.setdefault(x, y) != y or back.setdefault(y, x) != x:
            return None
    return fwd


def ask(
    paper_id: str,
    *,
    item: str,
    step: str,
    prompt_stage: str,
    payload: str,
    schema,
    check: Callable[[object], list[str]],
    model: str,
    thinking: str,
    context: dict | None = None,
    report: Callable[[str], None] | None = print,
    renumber=None,
    adapt=None,
    reuse_rejected: bool = False,
    on_truncation: str = "lower_thinking",
    max_attempts: int | None = None,
    max_output_tokens: int | None = None,
    attachments: tuple | list = (),
    stop_early: Callable[[object, list[str]], bool] | None = None,
):
    """`stop_early(reply, hard_problems)`: called after a rejected reply that parsed; True ends the
    call at once with ModelFailed carrying that reply and its problems, instead of re-sending the
    whole request (references: a few bad entries are asked again on their own, review 2026-12-14
    R10). Every attempt made is logged and charged as usual; nothing is sent after the stop."""
    prompt = assemble(prompt_stage)
    import hashlib  # noqa: PLC0415
    attachments = list(attachments or ())
    if attachments:
        payload_sha = hashlib.sha256(
            (payload + "\n" + "\n".join(
                mime + ":" + hashlib.sha256(data).hexdigest() for data, mime in attachments
            )).encode("utf-8")
        ).hexdigest()[:16]
    else:
        payload_sha = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
    REUSED.pop((paper_id, step), None)
    cached = replay(paper_id, step, payload_sha, prompt.text, schema, check, payload=payload, renumber=renumber,
                    adapt=adapt, reuse_rejected=reuse_rejected, model=model)
    if cached is not None:  # same request answered before and the reply still passes: no call, no cost
        if report:
            then = (REUSED.get((paper_id, step)) or {}).get("status_then")
            report(f"  {item}: reused the {'accepted' if then != 'error' else 'once-rejected (passes today’s checks)'} "
                   f"reply of an identical earlier request ({step}, $0)")
        return cached
    reason = model_blocked_reason()
    if reason:  # refused before anything is built, sent or logged
        raise ModelBlocked(f"{item}: {reason}")
    from google.genai import types

    logger = logger_for(paper_id)
    fixed_ceiling = int(max_output_tokens) if max_output_tokens is not None else None
    est_first = (len(prompt.text) + len(payload)) // 3 + IMAGE_TOKENS * len(attachments)
    out_tokens = fixed_ceiling if fixed_ceiling is not None else default_output_ceiling(thinking, est_first)
    def make_config(level: str):
        return types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=schema,
            thinking_config=types.ThinkingConfig(thinking_level=level),
            max_output_tokens=out_tokens,
            # no tools are used; switching it off also silences the SDK's AFC notice
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )

    config = make_config(thinking)
    # scripts/config.json: after N rejected replies the call thinks harder
    escalate_after, escalate_to = escalation()
    feedback = None
    last_problems: list[str] = []
    earlier: list[str] = []  # problems of every rejected attempt so far, in order, once each
    if max_attempts is None:
        max_attempts = max_attempts_allowed()
    else:
        max_attempts = min(int(max_attempts), max_attempts_allowed())
    image_parts = [types.Part.from_bytes(data=data, mime_type=mime) for data, mime in attachments]
    # one id per ask() so status.py can follow each call's attempts even when items share a name
    import uuid  # noqa: PLC0415
    call_id = uuid.uuid4().hex[:12]
    truncated = False  # a reply cut at MAX_TOKENS: thinking ate the output budget
    degenerated_count = 0
    last_degenerated = False
    last_reply = None
    for attempt in range(1, max_attempts + 1):
        if not truncated and not last_degenerated and attempt > escalate_after and thinking != escalate_to and LEVEL_RANK.get(thinking, 0) < LEVEL_RANK.get(escalate_to, 3):
            if report:
                report(f"  {item}: {attempt - 1} rejected replies, thinking {thinking} -> {escalate_to}")
            thinking = escalate_to
            if fixed_ceiling is None:
                out_tokens = default_output_ceiling(thinking, est_first)
            config = make_config(thinking)
        # [prompt, payload, *images, feedback?] — payload stays contents_02_text.txt
        parts = [payload, *image_parts] if feedback is None else [payload, *image_parts, feedback]
        response = None
        text = None
        result = None
        problems: list[str] = []
        error_message = None
        # cost ledger: refuse an unpriced model (never a spending cap: there is none); record
        # the request in one lock before it is sent, so parallel calls see each other and
        # a run killed mid-call still shows (an estimate of) what it cost
        from src import ledger  # noqa: PLC0415
        text_parts = [x for x in parts if isinstance(x, str)]
        est_in = (len(prompt.text) + sum(len(x) for x in text_parts)) // 3 + IMAGE_TOKENS * len(attachments)
        try:
            projected = ledger.project_call_usd(model, est_in, out_tokens)
            ledger.reserve(paper_id, {"call_id": call_id, "attempt": attempt, "step": step,
                                      "item": item, "model": model, "thinking": thinking,
                                      "est_input_tokens": est_in, "max_output_tokens": out_tokens}, projected)
        except ledger.BudgetExceeded as error:
            try:
                ledger.write_spend_report_md()
            except Exception:
                pass
            raise BudgetStop(f"{item}: {error}" if isinstance(error, ledger.Unpriced) else str(error)) from None
        started = time.perf_counter()
        try:
            response = generate(model, [prompt.text, *parts], config, report)
            text = genai_answer_text(response)
            result = schema.model_validate_json(text)
            problems = list(check(result) or [])
        except Exception as error:  # noqa: BLE001 - transport, parse and rule failures alike
            error_message = f"{type(error).__name__}: {error}"
            problems = [f"reply could not be used: {error_message[:2000]}"]
            result = None
        deg = degenerate_loop(text) if (result is None and text) else None
        if deg is not None:
            degenerated_count += 1
            last_degenerated = True
            problems = [
                f'reply degenerated: in {deg["section"]} -> {deg["field"]} it repeated '
                f'"{deg["unit"]}" {deg["repeats"]} times until the output limit. '
                f'Give each free-text field one short line (at most 200 characters), '
                f'use only the listed values for enum fields, close every string, '
                f'and return the complete JSON.'
            ]
        else:
            last_degenerated = False
        duration = time.perf_counter() - started
        # "advice:" problems are asked about once; if the model keeps its answer
        # after seeing that same advice in the feedback, it is accepted (the model may know better)
        hard = [p for p in problems if not p.startswith("advice:")]
        accepted = result is not None and (not problems or (
            not hard and feedback is not None and all(("- " + p) in feedback for p in problems)))

        def files(captured=response, sent=parts, found=problems):
            out = genai_request_files(
                prompt.text, sent, model=model, thinking=thinking,
                schema_name=schema.__name__, prompt_paths=prompt.paths,
            )
            if captured is not None:
                out.update(genai_response_files(captured))
            if found:
                out["problems.json"] = found
            return out

        safe_log(
            logger,
            files_builder=files,
            page_number=item,
            step_name=step,
            attempt=attempt,
            api="gemini",
            model=model,
            usage=genai_usage(response) if response is not None else {},
            duration_seconds=duration,
            status="success" if accepted else "error",
            error_message=error_message or ("; ".join(problems)[:4000] if problems else None),
            extra={
                **(context or {}),
                "call_id": call_id,
                "payload_sha256": payload_sha,
                "max_attempts": max_attempts,
                "max_output_tokens": out_tokens,
                "thinking_level": thinking,
                "finish_reason": finish_reason(response),
                "feedback_from_attempt": attempt - 1 if feedback else None,
            },
        )
        usage = genai_usage(response) if response is not None else {}
        unpriced = False
        try:
            call_usd = ledger.usd_for({"model": model, "timestamp": ledger._now(), "usage": usage}) if usage else 0.0
        except ValueError:  # cost.PriceMissing (the date left the price period mid-call): charge the projection
            call_usd, unpriced = projected, True
        done_entry = {"event": "done", "call_id": call_id, "attempt": attempt, "step": step,
                      "item": item, "model": model, "status": "success" if accepted else "error",
                      "usage": usage, "usd": round(call_usd, 6), "projected_usd": round(projected, 6),
                      **({"unpriced": True} if unpriced else {})}
        ledger.append(paper_id, done_entry)
        if ledger.run_id():  # every reservation gets its done line, paid or not (it ends the in-flight charge)
            tokens = (usage.get("input_tokens") or 0) + (usage.get("output_tokens") or 0) + (usage.get("thinking_tokens") or 0)
            reason = __import__("os").environ.get("LATEX_JATS_PAID_REASON", "fix-14d-regate")
            if reason not in ("fix-14d-regate", "changed-payload-no-replay"):
                reason = "fix-14d-regate"
            ledger.append_spend_report({
                "event": "done", "run_id": ledger.run_id(), "paper": paper_id, "stage": prompt_stage,
                "batch": item, "attempt": attempt, "call_id": call_id,
                "reason": reason,
                "projected_usd": round(projected, 6), "usd": round(call_usd, 6), "tokens": tokens,
            })
        if accepted:
            return result
        last_problems = problems
        last_reply = result
        if report:
            report(f"  {item}: attempt {attempt}/{max_attempts} rejected: {problems[0][:200]}"
                   + (f" (+{len(problems) - 1} more)" if len(problems) > 1 else ""))
        if stop_early is not None and result is not None and hard and attempt < max_attempts \
                and stop_early(result, hard):
            raise ModelFailed(
                f"{item}: stopped after attempt {attempt} for the caller's own retry: " + "; ".join(hard[:5]),
                call_id=call_id, reply=result, problems=hard,
            )
        if deg is not None:
            if degenerated_count >= 2 or attempt >= max_attempts:
                raise Degenerate(
                    f"reply degenerated twice in {deg['section']}.{deg['field']} (call {call_id})",
                    call_id=call_id,
                    section=deg["section"],
                    field=deg["field"],
                    unit=deg["unit"],
                    repeats=deg["repeats"],
                )
            feedback = cumulative_feedback(problems, earlier)
            earlier += [p for p in problems if p not in earlier]
            continue
        if result is None and finish_reason(response) == "MAX_TOKENS":
            if on_truncation == "raise":
                raise Truncated(f"{item}: reply cut at MAX_TOKENS", call_id=call_id)
            # thinking harder cannot help a reply that ran out of room: think less instead
            truncated = True
            lower = lower_thinking(thinking)
            if lower != thinking:
                if report:
                    report(f"  {item}: reply cut at the output limit, thinking {thinking} -> {lower}")
                thinking = lower
                config = make_config(thinking)
        if error_message and response is None:
            if attempt < max_attempts:  # no wait before giving up
                time.sleep(2 ** attempt)  # transport trouble: back off without polluting feedback
            continue
        feedback = cumulative_feedback(problems, earlier)
        earlier += [p for p in problems if p not in earlier]
    raise ModelFailed(
        f"{item}: no acceptable reply after {max_attempts} attempts: " + "; ".join(last_problems[:5]),
        call_id=call_id,
        no_response=response is None,
        reply=last_reply,
        problems=[p for p in last_problems if not p.startswith("advice:")],
    )
