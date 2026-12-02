---
name: create-sequence-diagram
description: Create consistent UML sequence diagrams for feature workflows. Reuse the drawing style and conventions, not the actors or architecture of previous projects.
---

# Skill: Sequence Diagram Convention

## 1. Purpose

Create readable, implementation-oriented UML sequence diagrams for feature workflows. Keep the drawing style consistent while choosing participants, data stores, APIs, and business terms from the current project.

## 2. Core Principles

- Describe who communicates with whom, in what order, and with what result.
- Organize a feature into numbered phases: `Step 1: ...`, `Step 2: ...`.
- Keep messages concise and specific.
- Show important success, failure, and conditional paths.
- Reuse the drawing conventions, not actors, services, database names, endpoints, or business rules from example projects.
- Keep the diagram at the service/architecture boundary by default.
- Prefer one diagram per coherent feature flow. Split very large flows when readability suffers.

## 3. Participants and Naming

- Put the initiating actor or client on the left, followed by APIs/services, then databases, messaging systems, external services, or storage as appropriate.
- Arrange participants roughly in interaction order, from left to right.
- Name participants by their role or architectural component, using the current project's terminology.
- Represent a human initiating or operating the flow as an actor. Represent software components and external systems as participants.
- Prefer service-level participants such as `Order Microservice`, `Payment Service`, or `Notification Service` when those boundaries exist in the current project.
- Do not split a microservice into separate participants for its Controller, Command Handler, Application Service, Repository, or internal functions by default. These belong to the same microservice boundary.
- Split internal components only when the distinction is essential to understanding the architecture, ownership, independent deployment, or meaningful asynchronous/concurrent behavior.
- Represent databases and external systems as separate participants when the service actually interacts with them.
- Do not add participants that do not take part in the flow. Avoid vague names such as `System` or `Module` when a specific role is known.
- Keep the level of abstraction consistent throughout the diagram.

## 4. Diagram Structure and Visual Style

- Use a short, action-oriented title when needed.
- Divide the sequence into horizontal phases with bold labels: `Step 1: ...`, `Step 2: ...`.
- Name each step after its purpose, such as requesting data, validating an order, processing a payment, or returning a result.
- Draw participant lifelines vertically and messages in chronological order from top to bottom.
- Keep related requests, processing, and responses close together.
- Use consistent participant names and terminology throughout the diagram.
- Focus on one feature scenario. Move unrelated workflows into separate diagrams.

## 5. Message-Writing Convention

Write each message as a short action phrase, optionally followed by relevant technical details.

Recommended patterns:

- `Request ...`
- `Query ...`
- `Return ...`
- `Create ...`
- `Validate ...`
- `Publish message: action="...", ...`
- `Consume message: action="..."`
- `Update <Entity> status=...`
- `Build query from ...`
- `Upload file` / `Return fileKey, size`
- `Return error ...`

When useful, include:
- HTTP method and endpoint, such as `POST /api/orders`.
- Important request parameters, such as `params(orderId, customerId)`.
- Query/filter criteria and the relevant entity or collection.
- Message/event name and important fields.
- Meaningful return data, state changes, or error outcomes.
- Relevant limits, timeouts, or policies.

Guidelines:
- Use verbs that clearly describe the operation: `Query`, `Create`, `Publish`, `Consume`, `Update`, `Delete`, `Upload`, `Return`.
- Make request and response directions unambiguous.
- Use actual field names and terminology from the current project.
- Include only parameters that help readers understand the flow.
- Keep message labels concise; use multiple lines when necessary.
- Do not invent endpoints, models, statuses, or technical details.

## 6. Service-Level Abstraction

- Treat each microservice as one participant by default.
- Show interactions between services and infrastructure, rather than reproducing the internal call stack.
- Internal operations such as controller handling, command dispatching, application logic, and repository access do not need separate lifelines.
- Represent relevant internal work as a concise message or action associated with the owning microservice.
- Show database interactions as messages between the microservice and the database when persistence is important to the feature.
- Split out a component only if it represents a meaningful architectural boundary, such as a separately deployed worker or an independently communicating service.
- Do not add detail merely because the implementation contains more classes or layers.

Example:

Preferred participants:
`Frontend` → `Order Microservice` → `MongoDB`

Avoid by default:
`Frontend` → `Order Controller` → `Command Handler` → `Order Repository` → `MongoDB`

The second version is appropriate only when those internal boundaries are themselves relevant to the design being explained.

## 7. Control-Flow Fragments

Use UML combined fragments to make branching and repetition explicit.

### `alt` — Alternative Paths

- Use `alt` when the flow differs by condition or outcome.
- Label each branch with a clear guard, such as `[validation passed]`, `[validation failed]`, `[query timeout]`, or `[query success]`.
- Show the corresponding result in each branch, such as returning an error or returning data.
- Use additional operands when there are multiple mutually exclusive outcomes.

### `loop` — Repeated Work

- Use `loop` when an action repeats for each item, record, batch, or while a condition holds.
- Add a concise guard, such as `[for each record]`, `[for each batch]`, or `[while items remain]`.
- Keep repeated interactions inside the loop boundary.
- Keep one-time setup and finalization outside the loop.

### Other Fragments

- Use `opt` for an optional interaction without a meaningful alternative branch.
- Use `par` only when interactions genuinely run concurrently and the concurrency matters to the feature.
- Do not use fragments for decoration.

## 8. Technical Details Worth Showing

Include interactions or actions when they materially affect the feature:

- Validation and rejection paths.
- Reads and writes to persistent storage.
- Events or messages published and consumed.
- State transitions and job lifecycle changes.
- Calls to external services and their responses.
- File creation, upload, metadata, checksums, and cleanup.
- Timeouts, retries, or concurrency when they affect behavior.

For asynchronous flows:
- Show the producer publishing the message/event.
- Show the consumer receiving and processing it.
- Show important results or status updates.
- Do not imply that publishing a message means the work has completed.

For batch flows:
- Show how work is split into batches when relevant.
- Show batch processing and important results/status updates.
- Show how the overall job is finalized when relevant.

For request/response flows:
- Show the incoming request, important backend interactions, and response.
- Use `loop` when processing repeats for each returned item.

## 9. Statuses, Data, and Errors

- Show status changes at the point they occur, using actual project status names.
- Distinguish entity-level state from item/batch-level state when both matter.
- Show important identifiers passed between stages, such as IDs, correlation IDs, batch IDs, or file keys.
- Include error paths that affect the caller-visible result or subsequent workflow.
- Avoid listing routine fields that do not affect the interaction.
- Never invent a successful response for a path that may fail.
- If error behavior is unknown, mark the assumption or ask for clarification when it materially affects the diagram.

## 10. Workflow for Creating a Diagram

1. Identify the feature boundary and initiating actor.
2. List the participating services and external systems.
3. Keep each microservice as one participant unless a separate boundary is necessary.
4. Write the main flow in chronological order.
5. Divide the flow into meaningful numbered steps.
6. Add `alt`, `loop`, `opt`, or `par` where needed.
7. Include important parameters, results, state changes, and side effects.
8. Verify names and technical details against the current project's requirements or source material.
9. Remove unnecessary internal implementation detail.
10. Check readability and ensure the diagram communicates the architecture and behavior clearly.

## 11. Final Quality Checklist

- [ ] Participants reflect the current project.
- [ ] Microservices are not unnecessarily split into internal layers.
- [ ] Participant names are specific and consistent.
- [ ] Steps are numbered, named by purpose, and ordered top to bottom.
- [ ] Messages use concise, action-oriented wording.
- [ ] Important parameters, results, state changes, and side effects are visible.
- [ ] Conditions use clearly labeled `alt` branches.
- [ ] Repeated work uses `loop` with a meaningful guard.
- [ ] Asynchronous publishing is not confused with task completion.
- [ ] Failure and timeout paths are shown when relevant and known.
- [ ] The diagram shows interactions rather than reproducing source code.
- [ ] No actors, endpoints, databases, or business rules are copied without evidence from the current feature.

## 12. Output Expectation

Produce a UML sequence diagram in the requested format, such as Mermaid or PlantUML. If no format is specified, choose one supported by the user's tools and keep the syntax valid.

When requirements are incomplete, mark assumptions clearly or ask only for missing information that materially changes the flow.