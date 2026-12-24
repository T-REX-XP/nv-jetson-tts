# cluster-visibility Delta

## ADDED Requirements

### Requirement: Ignore and restore engines from the engines page

The Engines & limits page SHALL let the operator ignore any listed engine
directly from its row and SHALL list ignored engines in a dedicated section
with a restore action; both use the same validated ignore-list setting as the
studio, and restored engines reappear everywhere immediately.

#### Scenario: Ignore an engine from its row

- **WHEN** the operator presses Ignore on an engine row
- **THEN** the engine disappears from the catalog table and studio dropdowns
  and appears in the Ignored engines section

#### Scenario: Restore an ignored engine

- **WHEN** the operator presses Restore on an ignored engine
- **THEN** it is removed from the ignore list and offered again where its
  availability allows
