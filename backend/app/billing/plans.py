"""Plans, their prices per provider and the limits each one enforces."""

from dataclasses import dataclass
from typing import Literal

from app.models.organization import OrgPlan, OrgType

Resource = Literal["workspaces", "competitors", "members"]


@dataclass(frozen=True)
class Plan:
    id: OrgPlan
    name: str
    # who can buy it; None for the free plan, which nobody buys
    org_type: OrgType | None
    usd_cents: int  # Stripe, per month
    kgs_tyiyn: int  # Finik, per 30 days
    limits: dict[Resource, int]


PLANS: dict[OrgPlan, Plan] = {
    OrgPlan.FREE: Plan(
        id=OrgPlan.FREE,
        name="Free",
        org_type=None,
        usd_cents=0,
        kgs_tyiyn=0,
        # registration already creates one workspace
        limits={"workspaces": 2, "competitors": 5, "members": 3},
    ),
    OrgPlan.INDIVIDUAL: Plan(
        id=OrgPlan.INDIVIDUAL,
        name="Individual",
        org_type=OrgType.PERSONAL,
        usd_cents=19_00,
        kgs_tyiyn=1_690_00,
        limits={"workspaces": 3, "competitors": 15, "members": 1},
    ),
    OrgPlan.TEAM: Plan(
        id=OrgPlan.TEAM,
        name="Team",
        org_type=OrgType.TEAM,
        usd_cents=49_00,
        kgs_tyiyn=4_290_00,
        limits={"workspaces": 10, "competitors": 50, "members": 20},
    ),
}
