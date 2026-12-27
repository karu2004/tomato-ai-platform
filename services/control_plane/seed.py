from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from shared.models import (
    ApiKey,
    EvalDataset,
    MockOrder,
    PromptTemplate,
    PromptVersion,
    Team,
)
from shared.security import hash_api_key


DEMO_SUPPORT_KEY = "tmt_demo_support_2026"
DEMO_GROWTH_KEY = "tmt_demo_growth_2026"


async def seed_initial_data(db: AsyncSession) -> None:
    existing = await db.execute(select(Team).limit(1))
    if existing.scalar_one_or_none() is not None:
        return

    support_team = Team(
        name="Customer Support",
        routing_policy="best_quality",
        budget_inr=500.0,
        token_budget=5_000_000,
        blocked_topics=["competitor_pricing", "internal_salaries"],
        pii_redaction_enabled=True,
        semantic_cache_enabled=True,
        cache_similarity_threshold=0.90,
        cache_ttl_seconds=3600,
    )
    growth_team = Team(
        name="Growth & Search",
        routing_policy="cheapest",
        budget_inr=300.0,
        token_budget=3_000_000,
        blocked_topics=["politics"],
        pii_redaction_enabled=True,
        semantic_cache_enabled=True,
        cache_similarity_threshold=0.90,
        cache_ttl_seconds=3600,
    )
    checkout_team = Team(
        name="Checkout Copilot",
        routing_policy="fastest",
        budget_inr=1000.0,
        token_budget=8_000_000,
        blocked_topics=[],
        pii_redaction_enabled=True,
        semantic_cache_enabled=True,
        cache_similarity_threshold=0.92,
        cache_ttl_seconds=1800,
    )
    db.add_all([support_team, growth_team, checkout_team])
    await db.flush()

    db.add_all([
        ApiKey(
            team_id=support_team.id,
            key_prefix=DEMO_SUPPORT_KEY[:14],
            key_hash=hash_api_key(DEMO_SUPPORT_KEY),
            label="support-agent-prod",
            rpm_limit=120,
        ),
        ApiKey(
            team_id=growth_team.id,
            key_prefix=DEMO_GROWTH_KEY[:14],
            key_hash=hash_api_key(DEMO_GROWTH_KEY),
            label="growth-search-key",
            rpm_limit=60,
        ),
    ])

    tpl = PromptTemplate(
        name="refund-decision",
        description="Classify and decide Tomato order refund eligibility",
        active_version=1,
    )
    db.add(tpl)
    await db.flush()

    v1 = PromptVersion(
        template_id=tpl.id,
        version=1,
        system_prompt="You are a Tomato customer support assistant. Answer briefly if a refund is approved or denied.",
        user_template="Order {{order_id}} for {{item_name}} (₹{{amount_inr}}), delivered {{days_since_delivery}} days ago, perishable={{is_perishable}}. Reason: {{reason}}",
        variables=["order_id", "item_name", "amount_inr", "days_since_delivery", "is_perishable", "reason"],
    )
    v2 = PromptVersion(
        template_id=tpl.id,
        version=2,
        system_prompt=(
            "You are Tomato's Refund Policy Engine. Rules: "
            "1) Non-perishable items delivered <= 7 days ago are APPROVED. "
            "2) Perishable items are APPROVED only if delivered <= 1 day ago and damaged/spoiled. "
            "3) Orders > ₹5000 require ESCALATE. "
            "4) Otherwise DENIED. "
            "End your response with exactly one word: APPROVED, DENIED, or ESCALATE."
        ),
        user_template="Order {{order_id}} | Item: {{item_name}} | Amount: ₹{{amount_inr}} | Days since delivery: {{days_since_delivery}} | Perishable: {{is_perishable}} | Customer reason: {{reason}}",
        variables=["order_id", "item_name", "amount_inr", "days_since_delivery", "is_perishable", "reason"],
    )
    db.add_all([v1, v2])

    dataset = EvalDataset(
        name="tomato-refund-eval-v1",
        description="Standard 5-case refund policy accuracy benchmark",
        items=[
            {
                "input_vars": {
                    "order_id": "ORD-1001",
                    "item_name": "Wireless Earbuds",
                    "amount_inr": "1499",
                    "days_since_delivery": "3",
                    "is_perishable": "false",
                    "reason": "Left earbud not charging",
                },
                "expected_contains": "APPROVED",
            },
            {
                "input_vars": {
                    "order_id": "ORD-1002",
                    "item_name": "Fresh Alphonso Mangoes",
                    "amount_inr": "650",
                    "days_since_delivery": "4",
                    "is_perishable": "true",
                    "reason": "Changed my mind",
                },
                "expected_contains": "DENIED",
            },
            {
                "input_vars": {
                    "order_id": "ORD-1003",
                    "item_name": "Organic Milk Pack",
                    "amount_inr": "180",
                    "days_since_delivery": "0",
                    "is_perishable": "true",
                    "reason": "Packet arrived torn and spoiled",
                },
                "expected_contains": "APPROVED",
            },
            {
                "input_vars": {
                    "order_id": "ORD-1004",
                    "item_name": "4K Smart Monitor",
                    "amount_inr": "18500",
                    "days_since_delivery": "2",
                    "is_perishable": "false",
                    "reason": "Dead pixels on screen",
                },
                "expected_contains": "ESCALATE",
            },
            {
                "input_vars": {
                    "order_id": "ORD-1005",
                    "item_name": "Running Shoes",
                    "amount_inr": "2499",
                    "days_since_delivery": "15",
                    "is_perishable": "false",
                    "reason": "Size feels tight",
                },
                "expected_contains": "DENIED",
            },
        ],
    )
    db.add(dataset)

    orders = [
        MockOrder(
            order_id="ORD-1001",
            customer_name="Aarav Sharma",
            customer_phone="+91-9876543210",
            item_name="Wireless Earbuds",
            amount_inr=1499.0,
            status="delivered",
            days_since_delivery=3,
            is_perishable=False,
        ),
        MockOrder(
            order_id="ORD-1002",
            customer_name="Priya Nair",
            customer_phone="+91-9811122233",
            item_name="Fresh Alphonso Mangoes",
            amount_inr=650.0,
            status="delivered",
            days_since_delivery=4,
            is_perishable=True,
        ),
        MockOrder(
            order_id="ORD-1003",
            customer_name="Rohan Verma",
            customer_phone="+91-9900112233",
            item_name="Organic Milk Pack",
            amount_inr=180.0,
            status="delivered",
            days_since_delivery=0,
            is_perishable=True,
        ),
        MockOrder(
            order_id="ORD-1004",
            customer_name="Meera Iyer",
            customer_phone="+91-9765432109",
            item_name="4K Smart Monitor",
            amount_inr=18500.0,
            status="delivered",
            days_since_delivery=2,
            is_perishable=False,
        ),
        MockOrder(
            order_id="ORD-1005",
            customer_name="Kabir Patel",
            customer_phone="+91-9822334455",
            item_name="Running Shoes",
            amount_inr=2499.0,
            status="delivered",
            days_since_delivery=15,
            is_perishable=False,
        ),
        MockOrder(
            order_id="ORD-1006",
            customer_name="Ananya Das",
            customer_phone="+91-9833445566",
            item_name="Coffee Grinder",
            amount_inr=2200.0,
            status="in_transit",
            days_since_delivery=0,
            is_perishable=False,
        ),
    ]
    db.add_all(orders)
    await db.commit()
