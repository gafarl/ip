# ADR 0011: Agronomy farms, cases and reviewed recommendations (phase 6b, provisional)

**Status:** accepted as provisional defaults, 3 December 2026. To be confirmed by GBO (decision D14, agronomy review policy; owner: technical head).

GBO has not answered D14. The spec review's default applies: **every recommendation requires review**. This record covers farms, farmer cases, recommendations, review, follow-up and outcomes. Nothing here contains agronomy knowledge: no doses, products, thresholds or claims are written, seeded or suggested by the system. GBO's agronomists enter them, and tests use obvious placeholders.

## Farms and cases

- A **farm** belongs to a customer organisation: name, crop, variety, irrigation source, free-text location, area (with unit), optional coordinates, and an `attributes` object.
- A **case** belongs to an organisation and optionally one of its farms. It records the crop, variety, plant age, growth stage, the problem, symptoms, severity, and an `attributes` object. Numbered `AG/2026-27/000001`.
- **Crop-specific facts live in `attributes`** (spec-review 4.9 #2), a flat object of text, numbers, booleans or text lists with `snake_case` names (at most 30). The spec's mango-only fields (`paclobutrazol_history`, `pump_capacity_litres`) are therefore not columns; they are entries a user adds. GBO can later configure field sets per crop. Photos (`photo_file_ids`) and soil/water test files are not linked yet.
- Case status: `open` → `assigned` (set when someone is assigned) → `investigating` → `recommendation_given` (set by the system when a recommendation is approved) → `follow_up` → `resolved` → `closed`. People move a case only along the allowed manual steps (`INVALID_TRANSITION`); `closed` is final (`CASE_CLOSED`), and a resolved or closed case takes no new recommendation.

## Recommendations and the review gate (D14, S4)

- A recommendation holds the advice text, product lines (product, free-text dose, method, timing), safety notes, source references, an `ai_generated` label and an optional follow-up date.
- **The author is the signed-in person**, set by the server. A request that includes `author_id`, `recommended_by`, `review_status` or reviewer fields is refused (422). `ai_generated` is a declaration by the author, since no AI is connected; it does not change the rules.
- **Every recommendation starts `pending_review`.** `not_required` from the spec is not offered.
- **Approve or reject** needs `agronomy.recommendations.review` (company-wide) and **a different person than the author** (409 `SELF_REVIEW`; also a database check). This holds for `super_admin`, who has both permissions, and for AI-labelled drafts. Rejection needs a reason. A decision uses `If-Match`, so a reviewer who read an earlier edit is refused (412) rather than approving text they did not see.
- The author can edit a recommendation only while it is pending (`NOT_AUTHOR`, `INVALID_STATUS`). Approved and rejected recommendations are fixed; advice changes by writing a new one.
- Approval moves an open, assigned or investigating case to `recommendation_given`. Rejection leaves the case status alone.
- All of it is audited, with the reviewer's reason.

## Follow-up and outcome

An approved recommendation can have a follow-up date and a recorded outcome (`effective`, `partly_effective`, `not_effective`, `unknown`) with notes, by `agronomy.cases.manage`. Outcomes on pending or rejected recommendations are refused (`NOT_APPROVED`). Recording again replaces the outcome (audited). `GET /agronomy/recommendations?follow_up_by=DATE` lists approved ones due without an outcome.

## No customer messaging

Nothing in this phase contacts a farmer: no WhatsApp, SMS or email, and no endpoint exposes a recommendation to a customer. The web screens say pending and rejected advice must not be passed on. Sending approved advice to farmers needs its own decision (channel, consent, wording).

## Not built

Retention and consent for farmer data (S10, GBO decision 7: location and photos are personal data), photo and test-file attachments, per-crop configured field sets, a field-level "reviewer sees a diff" view, reviewer assignment or SLAs, AI generation, and outbox events for agronomy.

## Questions for GBO (D14 and related)

Who may approve: any `technical_reviewer`, or only for certain crops or product types? Is `not_required` ever allowed (for example plain information with no product)? Must a reviewer be senior to the author? Should AI-labelled drafts need two reviewers? Which crops need configured detail fields? What is the retention period for farmer location and photos, and what consent must be recorded?
