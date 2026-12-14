"""Shared reasoning policy for selection, composition and offline judging."""

BASIC_AMENITY_POLICY = """
SHARED BASIC-AMENITY REASONING POLICY
Distinguish direct facts, direct implications, limited ordinary-amenity inferences,
and unresolved gaps. Missing a facilities tag alone does not prove absence: read
the full description, activities, facilities and other fields of the SAME record.
Direct implications are valid, e.g. a wheelchair-accessible restroom establishes
a restroom, but an ordinary restroom does not establish wheelchair accessibility.

Case-by-case common-sense inference is permitted ONLY for ordinary baseline
amenities that visitor-facing facilities of the evidenced type and scale would
normally provide, such as a standard restroom at an established large public
museum. The record must establish the venue type, scale and visitor access; a
familiar name alone is insufficient. Explain those premises and label the result
as a reasonable inference, not an explicit listing or confirmed fact. Do not turn
this into a universal rule for every park, garden, farm or place of worship.
Known contrary information overrides the inference. If the user specifically
requires a confirmed/advertised amenity, inference alone cannot satisfy it.

This limited permission does NOT establish the requested venue/service type or
a distinctive experience. A bar is not a cafe without evidence that it serves
the requested cafe experience. Skyline views do not establish river views. Do
not infer AC, Wi-Fi, power outlets, private rooms, step-free/wheelchair access,
specialized toilets, parking entitlement, opening/visitor/event hours, ticket
eligibility or price applicability from size, class or a nearby facility.

For an ordinary amenity accepted through this policy, selection and evidence
criteria may be considered satisfied by a qualified, explained inference. Cite
the actual source premises when requested; never invent an amenity field. In
the user answer, express the inference proportionately (likely/normally available,
not explicitly listed) rather than guaranteeing it. Judge the qualification as
part of the claim. An unsupported categorical guarantee is still unsupported.
Selection reasons, the final answer and model memory about the named venue are
not new evidence. An unresolved mandatory condition outside this narrow policy
still prevents selecting the venue as a fulfilling option; adding a caveat does
not waive that condition. Missing optional features alone need not exclude it.
""".strip()
