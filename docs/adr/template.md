# ADR-NNNN: Short title

- Status: Proposed
- Date: YYYY-MM-DD

<!-- Copy this file to NNNN-short-title.md. Status moves from Proposed to Accepted;
     a later ADR that replaces this one sets it to "Superseded by ADR-NNNN". -->

## Context

<!-- What problem forces a decision now? Separate what we measured ourselves from
     what others report, and give numbers with their date and source. -->

## Options

<!-- Two to four realistic options. For each one, give its trade-offs and, where
     possible, a measured or estimated cost. -->

## Decision

<!-- The chosen option and why, in a few sentences. Say why at least one other
     option was rejected, and what this decision deliberately leaves open. -->

## Consequences

<!-- Ask every question below, but write only the ones with a real answer.
     Group the bullets as Positive, Negative and Follow-ups.

     Infrastructure and operations
     - Billing: is it charged per use or per hour it exists? What does one full run cost?
     - Network path: where does traffic go, and what sits in between (NAT, endpoints)?
     - Lifecycle: what happens on create, on expiry and on `cdk destroy`, with data inside?
     - Interruption: what if it stops halfway? Is a re-run idempotent?
     - Permissions: which role needs what? Are there secrets, and where do they live?

     Data
     - Correctness: can the result be wrong, and how would we notice?
     - Schema and time: what if the source or its fields change over the window?
     - Observability: which signal (row counts, type mix, ratios) shows it works?

     Decision quality
     - Reversibility: is this a one-way or a two-way door? What does undoing it cost?
     - Dependencies: which later decisions does this open or constrain?
     - Communication: what must the README or a reader be told about its limits? -->

### Positive

### Negative

### Follow-ups
