"""Project-approved price labels, shared by planning and selection."""

QUALITATIVE_PRICE_BANDS = {
    'cheap': (0, 100000),
    'medium': (300000, 1000000),
    'high': (1000000, None),
}

QUALITATIVE_PRICE_POLICY = """
APPLICATION QUALITATIVE PRICE LEVELS — ORIGINAL VND BOUNDS
Use these project-configured meanings only for an explicit PRICE request without
a numeric budget. They are not assertions about typical market prices:
- cheap / budget-priced / giá rẻ / bình dân / giá tiết kiệm:
  min_amount=0,max_amount=100000,exact_amount=null.
- medium-priced / mid-range price / giá trung bình / giá tầm trung:
  min_amount=300000,max_amount=1000000,exact_amount=null.
- high-priced / giá cao / mức giá cao:
  min_amount=1000000,max_amount=null,exact_amount=null.
All stated endpoints are inclusive. Preserve the gap (100000,300000) and the
shared endpoint 1000000 between medium and high. Do not invent a different band
by venue type. Understand natural paraphrases and accented Vietnamese in context.

An explicit numeric budget overrides a qualitative price label. Free admission
uses exact_amount=0, never the cheap range. A luxurious design, premium experience,
hotel star class or "cao cấp" alone does not establish a high-price request.
"Không cần rẻ" and "không quan tâm giá" do not request the cheap range. Preserve
optional wording; never turn a preferred price into a mandatory condition.
"Không quá cao" does not request the high-price lower bound. An ambiguous phrase
such as "giá ổn" is not automatically one of these bands; preserve it in the query
without manufacturing a numeric interval. "Ngon", "đáng ghé", "nổi tiếng" and a
general recommendation request alone are not price requests: cost stays null.

Planner: choose the documented purchase type (room, food_drink, entrance, etc.).
Keep the original label and relevant product/unit wording in search_query. Do
not put price in criteria, invent a room capacity, per-person meal total or
billing unit. Use these original bounds; do not apply the retrieval multiplier.
Other roles: use these as original requested bounds, keep your own output schema.

Code may widen only the upper bound for candidate retrieval. Thus cheap's
original 0..100000 becomes allowance 0..200000, medium's original
300000..1000000 becomes allowance 300000..1300000, and high remains
1000000..no cap. Do not widen again or claim that allowance is the original band.
The response writer must verify applicable product/unit and disclose a material
exceedance rather than claim an over-budget POI fits the requested price level.

ABSTRACT EXTRACTION EXAMPLES — S is a service, X the user's explicit amount
- "Find S at a cheap price" => original cost range 0..100000 VND.
- "Find S at a mid-range price" => original cost range 300000..1000000 VND.
- "Find S at a high price" => original cost min_amount=1000000,max_amount=null.
- "Find S, cheap, under X VND" => the explicit upper bound X wins.
Never copy a hypothetical service, place or additional feature from examples.
""".strip()
