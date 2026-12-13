"""Load jurisdiction clocks and the internal SLO policy."""

from dataclasses import dataclass
from pathlib import Path

from dsr_pipeline.models import JURISDICTIONS, REQUEST_TYPES
from dsr_pipeline.paths import read_yaml, repo_root

CLOCK_KINDS = ("calendar_month", "calendar_days", "business_days")


@dataclass(frozen=True)
class RequestRule:
    kind: str
    amount: int
    extension_amount: int | None
    notice_within: int | None
    statutory_ack_business_days: int | None
    deemed_refusal_on_miss: bool
    basis: str
    note: str

    @property
    def extension_allowed(self) -> bool:
        return self.extension_amount is not None


@dataclass(frozen=True)
class JurisdictionRule:
    code: str
    citation: str
    citation_url: str
    statute_url: str
    guidance: str
    guidance_url: str
    clock_starts: str
    verification_pauses_clock: bool
    adjust_to_next_working_day: bool
    requests: dict[str, RequestRule]


@dataclass(frozen=True)
class Rulebook:
    display_timezone: str
    jurisdictions: dict[str, JurisdictionRule]

    def rule_for(self, jurisdiction: str, request_type: str) -> tuple[JurisdictionRule, RequestRule]:
        try:
            jurisdiction_rule = self.jurisdictions[jurisdiction]
        except KeyError as exc:
            raise ValueError(f"unknown jurisdiction {jurisdiction!r}") from exc
        try:
            request_rule = jurisdiction_rule.requests[request_type]
        except KeyError as exc:
            raise ValueError(
                f"unknown request type {request_type!r} for {jurisdiction}"
            ) from exc
        return jurisdiction_rule, request_rule


@dataclass(frozen=True)
class SloPolicy:
    acknowledge_within_business_days: int
    complete_calendar_days_before_legal_due: int
    on_time_target_percent: int
    opt_out_within_business_days: int
    escalate_when_calendar_days_remaining_at_most: int
    escalate_opt_out_when_business_days_remaining_at_most: int


def jurisdictions_path() -> Path:
    return repo_root() / "config" / "jurisdictions.yaml"


def slo_path() -> Path:
    return repo_root() / "config" / "slo.yaml"


def load_rulebook(path: Path | None = None) -> Rulebook:
    payload = read_yaml(path or jurisdictions_path())
    timezone_name = payload["display_timezone"]
    if not isinstance(timezone_name, str) or not timezone_name:
        raise ValueError("display_timezone is required")
    jurisdictions: dict[str, JurisdictionRule] = {}
    raw_jurisdictions = payload["jurisdictions"]
    for code in JURISDICTIONS:
        if code not in raw_jurisdictions:
            raise ValueError(f"jurisdictions.yaml is missing {code}")
        jurisdictions[code] = _jurisdiction(code, raw_jurisdictions[code])
    return Rulebook(display_timezone=timezone_name, jurisdictions=jurisdictions)


def suggest_jurisdiction(region_hint: str | None, path: Path | None = None) -> str | None:
    """A suggestion for the operator to confirm, or None. Never a decision."""

    region = (region_hint or "").strip().upper()
    for code, regions in read_yaml(path or jurisdictions_path())["region_hints"].items():
        if region in regions:
            return code
    return None


def load_slo(path: Path | None = None) -> SloPolicy:
    payload = read_yaml(path or slo_path())
    return SloPolicy(
        acknowledge_within_business_days=_positive(payload, "acknowledge_within_business_days"),
        complete_calendar_days_before_legal_due=_positive(
            payload, "complete_calendar_days_before_legal_due"
        ),
        on_time_target_percent=_positive(payload, "on_time_target_percent"),
        opt_out_within_business_days=_positive(payload, "opt_out_within_business_days"),
        escalate_when_calendar_days_remaining_at_most=_non_negative(
            payload, "escalate_when_calendar_days_remaining_at_most"
        ),
        escalate_opt_out_when_business_days_remaining_at_most=_non_negative(
            payload, "escalate_opt_out_when_business_days_remaining_at_most"
        ),
    )


def _jurisdiction(code: str, raw: dict) -> JurisdictionRule:
    if raw["clock_starts"] != "receipt":
        raise ValueError(f"{code} must clock from receipt")
    if raw["verification_pauses_clock"] is not False:
        raise ValueError(f"{code} must not pause the clock for verification")
    requests: dict[str, RequestRule] = {}
    for request_type in REQUEST_TYPES:
        if request_type not in raw["requests"]:
            raise ValueError(f"{code} is missing a clock for {request_type}")
        requests[request_type] = _request_rule(f"{code}.{request_type}", raw["requests"][request_type])
    return JurisdictionRule(
        code=code,
        citation=str(raw["citation"]),
        citation_url=str(raw["citation_url"]),
        statute_url=str(raw.get("statute_url") or ""),
        guidance=str(raw.get("guidance") or ""),
        guidance_url=str(raw.get("guidance_url") or ""),
        clock_starts="receipt",
        verification_pauses_clock=False,
        adjust_to_next_working_day=bool(raw["adjust_to_next_working_day"]),
        requests=requests,
    )


def _request_rule(label: str, raw: dict) -> RequestRule:
    kind = raw["kind"]
    if kind not in CLOCK_KINDS:
        raise ValueError(f"{label} has unknown clock kind {kind!r}")
    extension_amount = raw["extension_amount"]
    notice_within = raw["notice_within"]
    if (extension_amount is None) != (notice_within is None):
        raise ValueError(f"{label} must set extension_amount and notice_within together")
    if extension_amount is not None and int(extension_amount) < 0:
        raise ValueError(f"{label} extension_amount must be >= 0")
    ack = raw["statutory_ack_business_days"]
    return RequestRule(
        kind=kind,
        amount=_require_positive(label, "amount", raw["amount"]),
        extension_amount=None if extension_amount is None else int(extension_amount),
        notice_within=None if notice_within is None else int(notice_within),
        statutory_ack_business_days=None if ack is None else int(ack),
        deemed_refusal_on_miss=bool(raw["deemed_refusal_on_miss"]),
        basis=str(raw["basis"]),
        note=str(raw.get("note") or ""),
    )


def _positive(payload: dict, key: str) -> int:
    value = int(payload[key])
    if value <= 0:
        raise ValueError(f"{key} must be > 0")
    return value


def _non_negative(payload: dict, key: str) -> int:
    value = int(payload[key])
    if value < 0:
        raise ValueError(f"{key} must be >= 0")
    return value


def _require_positive(label: str, key: str, value: object) -> int:
    number = int(value)  # type: ignore[arg-type]
    if number <= 0:
        raise ValueError(f"{label}.{key} must be > 0")
    return number
