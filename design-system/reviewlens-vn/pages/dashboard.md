# Dashboard Overrides

## Product and Scope

- Read-only local exploration of the verified UIT-ViSFD serving artifact.
- Never present dataset annotations as model predictions, live customer monitoring or representative business outcomes.
- Overview statistics use only the selected split. Aspect/sentiment/search filters apply to the review explorer, not silently to overview denominators.
- Quality and provenance views always describe the complete corpus and explicitly disclose that scope.

## Implementation

- User-selected stack: semantic HTML, plain CSS, vanilla JavaScript and Python standard-library HTTP server.
- No runtime CDN, external fonts, tracking or chart package. Use system Segoe UI/sans-serif and tabular numerals; monospace is reserved for identifiers.
- Follow the master app-shell direction, primary blue and amber warnings. Use navy body text, white cards, subtle blue-gray borders and generous card interiors.
- Primary actions use blue. Positive/negative/neutral are green/coral/amber, always accompanied by text and numeric values. OTHERS is visually separate and has no sentiment.
- Sidebar navigation, compact global split selector, four KPI cards, stacked aspect bars, sentiment donut, evidence explorer, quality diagnostics and provenance.
- Charts have textual values and an accessible data-table alternative. Native dialog provides modal focus containment and Escape dismissal.
- Read-only downloads are JSON with explicit annotation origin and filter scope.
- Support mobile at 375px, tablet and desktop; preserve keyboard focus, reduced motion, visible labels and no page-level horizontal overflow.
