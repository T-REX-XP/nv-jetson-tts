# direction-benchmark Specification

## Purpose

Defines how direction quality is measured: gold fixtures, scoring metrics, evidence production, and config promotion from the comparison workflow.

## Requirements

### Requirement: Gold fixtures with documented verification

The project SHALL maintain versioned gold fixtures mapping source clips to expected speakers (and emotions where labeled), each with a documented verification source.

#### Scenario: Fixture labels verifiable
- **WHEN** a fixture label is questioned
- **THEN** its documented source (dictionary, grammar reference, or manual verification note) can be consulted

#### Scenario: Fixtures versioned
- **WHEN** attribution rules change and a fixture no longer matches
- **THEN** the fixture is updated deliberately in a commit, not silently

### Requirement: Scoring metrics

The scorer SHALL compute, per config run: speaker accuracy per clip, cast consistency (one canonical name per character across the book), gender-mapping correctness against the voice catalog, and emotion accuracy where gold labels exist.

#### Scenario: Speaker accuracy
- **WHEN** a plan assigns speakers to fixture clips
- **THEN** accuracy is the fraction of clips whose primary-piece speaker matches gold

#### Scenario: Cast consistency
- **WHEN** the same real character appears under multiple names in one plan
- **THEN** cast consistency penalizes the split

### Requirement: Evidence via repo scripts only

Benchmark outputs SHALL be JSON files under `results/` produced by repo scripts; hand-edited result files are not valid evidence.

#### Scenario: Reproducible run
- **WHEN** a benchmark report is committed
- **THEN** re-running the documented command regenerates an equivalent report

### Requirement: Compare-time scoring and promotion

The comparison workflow SHALL score up to 4 provider/model configs on fixtures or selected chapters and allow promoting a config to the book or global default.

#### Scenario: Score column
- **WHEN** a user runs compare with fixtures selected
- **THEN** each run row shows its metric scores next to the side-by-side table

#### Scenario: Promotion persists
- **WHEN** a user promotes a config
- **THEN** subsequent Direct book runs default to that provider/model for the book (or globally), surviving restarts
