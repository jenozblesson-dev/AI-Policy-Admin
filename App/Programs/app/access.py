"""Who may see what. It goes by a person's job, so a change of job counts at once.

D  accounts, units, values, movements, charges, tax, requests       S  that payments are stopped, by whom and since when
Q  a client's bank account: the name on it and the last 4 digits    T  what was done alone, second checks, switches
R  warning signs found in a request
"""
from dataclasses import dataclass

TEAM_LEADER, PAYMENTS_MANAGER, HEAD_OF_SERVICE, HEAD_OF_COMPLIANCE = (
    "Customer Services team leader", "Payments Manager", "Head of Customer Services", "Head of Compliance")
MLRO, SENIOR_AML = "Money Laundering Reporting Officer (MLRO)", "Senior AML Analyst and deputy MLRO"
NEW_BUSINESS, HEAD_OF_NEW_BUSINESS = "New Business adviser", "Head of New Business"


@dataclass(frozen=True)
class Access:
    groups: frozenset = frozenset()
    one_at_a_time: bool = False  # the Data Protection Officer looks at one person, and never at a list
    full_bank_numbers: bool = False  # only on the payments list


def _may(groups, **more):
    return Access(frozenset(groups), **more)


SERVICE, READER, AML = _may("DQR"), _may("D"), _may("DQRS")
NOTHING = Access()

JOBS = {
    "New joiner in Customer Services": SERVICE,
    "Customer Services adviser": SERVICE,
    "Client Care desk lead": SERVICE,
    "Customer Services team leader": _may("DQRT"),
    "Head of Customer Services": _may("DQRT"),
    NEW_BUSINESS: READER,
    HEAD_OF_NEW_BUSINESS: READER,
    "Complaint handler": READER,
    "Complaints Manager": READER,
    "AML Analyst": AML,
    "Senior AML Analyst and deputy MLRO": AML,
    "Money Laundering Reporting Officer (MLRO)": AML,
    "Payments Manager": _may("DQRT", full_bank_numbers=True),
    "Head of Compliance": _may("DRT"),
    "Data Protection Officer": _may("DQR", one_at_a_time=True),
}


def sees_stops(job):
    """The AML team."""
    return "S" in JOBS.get(job, NOTHING).groups


def of(account):
    """A job that is not in the table sees nothing."""
    return JOBS.get(account["job"], NOTHING)
