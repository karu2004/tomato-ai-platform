import random
from shared.providers_catalog import PROVIDER_CATALOG, get_enabled_providers


def resolve_candidate_routes(
    requested_model: str,
    policy: str,
) -> tuple[list[tuple[str, str]], str | None]:
    """
    Return (ordered list of (provider, model) candidates, ab_variant).
    - If requested_model explicitly matches a known model or provider/model, try that first,
      then fallback to other enabled providers.
    - If requested_model is 'auto' or unknown, order enabled providers by team routing policy.
    """
    enabled = get_enabled_providers()
    if not enabled:
        return [], None

    # Check if requested_model explicitly targets a known provider's model
    explicit_provider = None
    for pname in enabled:
        spec = PROVIDER_CATALOG[pname]
        if requested_model in (spec.default_model, spec.fast_model, spec.quality_model):
            explicit_provider = pname
            break
        if requested_model.startswith(f"{pname}/"):
            explicit_provider = pname
            requested_model = requested_model.split("/", 1)[1]
            break

    ab_variant = None
    if policy == "fastest":
        ordered = sorted(enabled, key=lambda p: PROVIDER_CATALOG[p].speed_rank)
        pick_model = lambda p: PROVIDER_CATALOG[p].fast_model
    elif policy == "best_quality":
        ordered = sorted(enabled, key=lambda p: PROVIDER_CATALOG[p].quality_rank)
        pick_model = lambda p: PROVIDER_CATALOG[p].quality_model
    elif policy == "ab_test":
        ordered = list(enabled)
        if len(ordered) >= 2 and random.random() < 0.5:
            ordered[0], ordered[1] = ordered[1], ordered[0]
            ab_variant = f"variant_B:{ordered[0]}"
        else:
            ab_variant = f"variant_A:{ordered[0]}"
        pick_model = lambda p: PROVIDER_CATALOG[p].default_model
    else:  # cheapest (default)
        ordered = sorted(enabled, key=lambda p: PROVIDER_CATALOG[p].cost_rank)
        pick_model = lambda p: PROVIDER_CATALOG[p].default_model

    routes: list[tuple[str, str]] = []
    if explicit_provider:
        routes.append((explicit_provider, requested_model))
        for p in ordered:
            if p != explicit_provider:
                routes.append((p, pick_model(p)))
    else:
        for p in ordered:
            routes.append((p, pick_model(p)))

    return routes, ab_variant
