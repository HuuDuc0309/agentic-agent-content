---
name: architecture-diagram
description: Create clear, layered, reusable software system architecture diagrams using Mermaid flowchart TB. Use when asked to draw, redesign, explain, document, or visualize an overall system architecture, including clients, gateways, domain services, infrastructure, databases, message brokers, object storage, external APIs, shared contracts, and communication flows.
---

# Architecture Diagram Skill

## 1. Purpose

This skill specializes in creating **Overall System Architecture Diagrams**.

The goal is to transform technical descriptions, source code structures, infrastructure configurations, or existing architecture diagrams into a clean, easy-to-understand Mermaid diagram.

Every diagram must prioritize:

- Clear architectural layers.
- Explicit service responsibilities.
- Easy-to-follow communication flows.
- Minimal crossing connections.
- Consistent visual conventions.
- Accurate representation of the actual system.

The output must help developers understand the entire system at a glance.

## 2. Default Architecture Layout

Always use Mermaid:

`flowchart TB`

Organize the architecture into these logical layers, from top to bottom:

1. Client
2. BFF / API Gateway
3. Domain Services
4. Infrastructure / Data Layer

Additional components may be placed outside these layers when appropriate:

- External APIs
- Shared Contracts / Packages
- Shared Workspace
- Monitoring / Observability
- Authentication Providers

Do not create empty layers when they are not relevant.

## 3. Layer Definitions

### Layer 1: Client

Contains user-facing applications.

Examples:

- Web application
- Mobile application
- Desktop application
- Admin dashboard

Example:

```mermaid
subgraph CLIENT["Client"]
    WEB["Web App<br/>React + TypeScript<br/>:5173"]
end
```

### Layer 2: BFF / API Gateway

Contains the main entry point for client requests.

Responsibilities:

- Public API endpoints.
- Request routing.
- Authentication and authorization.
- Internal service orchestration.
- SSE / WebSocket proxying when applicable.

Example:

```mermaid
subgraph BFF["BFF / API Gateway"]
    CORE["Core API — FastAPI :8000<br/>/api/* (public)<br/>/internal/* (internal)"]
end
```

If the system has a single gateway, make this role visually explicit.

Never assume every system has a gateway.

### Layer 3: Domain Services

Contains services responsible for specific business domains.

Examples:

- Agent Service
- User Service
- Payment Service
- Footage Service
- Notification Service
- Search Service
- Media Worker

Each service must be represented as an individual node.

Use a separate subgraph:

```mermaid
subgraph DOMAIN["Domain Services"]
    SERVICE_A["Service A<br/>FastAPI :8001<br/>Business responsibility"]
    SERVICE_B["Service B<br/>FastAPI :8002<br/>Business responsibility"]
    WORKER["Background Worker<br/>Message Consumer<br/>No HTTP API"]
end
```

Service labels should contain:

- Service name.
- Technology or framework.
- Port, if applicable.
- Main responsibility.
- Important implementation details, if useful.

For workers, explicitly state whether they expose HTTP APIs or consume messages.

### Layer 4: Infrastructure / Data Layer

Contains infrastructure shared by or used by application services.

Examples:

- PostgreSQL
- Redis
- RabbitMQ
- Kafka
- MinIO / S3
- Elasticsearch
- Vector Database

Example:

```mermaid
subgraph DATA["Infrastructure / Data Layer"]
    PG[("PostgreSQL<br/>core · agent · footage")]
    RMQ[("RabbitMQ<br/>Job Queues")]
    MINIO[("MinIO / S3<br/>Object Storage")]
end
```

Show logical separation such as database schemas, buckets, queues, exchanges, and DLQs when they are relevant.

Do not assume all services connect to all infrastructure components.

## 4. External Components

Place external APIs and third-party services outside the main infrastructure layer.

Example:

```mermaid
EXTERNAL["Anthropic-compatible API<br/>Claude Model"]
```

Connect them only to the service that actually uses them.

## 5. Shared Contracts and Workspace

Shared code packages must be represented separately from runtime services.

Example:

```mermaid
CONTRACTS["Shared Contracts<br/>DTO · API Contracts<br/>SSE Events · Error Responses<br/>RMQ Topology"]
```

Use dashed arrows to indicate import or dependency relationships:

```mermaid
CONTRACTS -.->|import| CORE
CONTRACTS -.->|import| AGENT
```

For shared runtime workspaces, use a separate node:

```mermaid
WS[/"Shared Agent Workspace<br/>CLAUDE.md · Skills · Context"/]
```

Do not confuse shared packages with runtime communication.

## 6. Connection Rules

Use arrows to communicate the type and direction of interaction.

### Synchronous HTTP

```mermaid
WEB -->|"REST /api/*"| CORE
CORE -->|"REST /internal/*"| SERVICE
```

### SSE / Streaming

```mermaid
CORE -->|"SSE Proxy"| AGENT
AGENT -->|"SSE Events"| CORE
```

### Message Queue

```mermaid
SERVICE -->|"Publish Job"| RMQ
RMQ -->|"Consume Job"| WORKER
```

### Database Access

```mermaid
SERVICE --> PG
```

Use an undirected connection (`---`) only when showing a general relationship rather than a directional operation.

### Object Storage

```mermaid
SERVICE -->|"PUT / GET / Presigned URL"| MINIO
WORKER -->|"Upload processed media"| MINIO
```

### Shared Package Dependencies

```mermaid
CONTRACTS -.->|"import"| SERVICE
```

### External API

```mermaid
SERVICE -->|"SDK / API Request"| EXTERNAL
```

Every connection must represent a real or explicitly documented dependency.

Never invent connections.

## 7. Visual Organization Rules

Follow these rules strictly:

1. Always prefer `flowchart TB` for the overall architecture.
2. Keep the main request flow from top to bottom.
3. Group related services into subgraphs.
4. Put the database and infrastructure near the bottom.
5. Place shared contracts outside the primary request flow.
6. Place external APIs beside or outside the domain layer.
7. Minimize crossing arrows.
8. Avoid unnecessary connections between unrelated services.
9. Use short, descriptive labels.
10. Use `<br/>` for line breaks inside Mermaid node labels.
11. Do not put long explanations inside nodes.
12. Use Vietnamese explanations outside the diagram when the user speaks Vietnamese.
13. Keep all Mermaid node IDs unique.
14. Do not create excessively nested subgraphs.

## 8. Naming Conventions

Use consistent node IDs:

| Prefix | Meaning |
|---|---|
| WEB | Client application |
| CORE | Main API / Gateway |
| AGENT | Agent service |
| FOOT | Domain service |
| WORKER | Background worker |
| PG | PostgreSQL |
| RMQ | RabbitMQ |
| MINIO | Object storage |
| CONTRACTS | Shared packages |
| EXTERNAL | Third-party API |
| WS | Shared workspace |

Adapt names to the actual system.

Node IDs must be unique.

## 9. Information Extraction Process

Before drawing, analyze the supplied architecture information.

Extract:

1. Applications and clients.
2. Gateway and public endpoints.
3. Internal endpoints.
4. Domain services.
5. Background workers.
6. Databases and schemas.
7. Message brokers, queues, and exchanges.
8. Object storage and buckets.
9. External APIs.
10. Shared packages and dependencies.
11. Actual communication directions.
12. Important security boundaries.

Build an internal dependency map before generating Mermaid.

Do not immediately draw from raw technical descriptions without identifying relationships.

## 10. Accuracy Rules

Accuracy is more important than visual completeness.

- Never invent services, technologies, ports, endpoints, queues, or databases.
- Do not assume a worker exposes HTTP.
- Do not assume workers connect directly to databases.
- Do not assume every service uses every database.
- Distinguish public APIs from internal APIs.
- Distinguish synchronous requests from asynchronous jobs.
- Distinguish object storage from relational databases.
- Preserve important architectural constraints.
- If information is missing, omit it or mark it as unspecified.
- Never silently change the original architecture.

## 11. Output Format

When asked to draw an overall architecture diagram, produce:

### A. Architecture Diagram

One primary Mermaid `flowchart TB` diagram following the standard layered layout.

### B. Main Communication Flows

Briefly explain the main connections:

- Client → Gateway.
- Gateway → Domain Services.
- Domain Services → Infrastructure.
- Workers ↔ Message Broker.
- Services → External APIs.

Only explain flows that exist in the supplied architecture.

### C. Component Responsibilities

Provide a concise table:

| Component | Responsibility |
|---|---|
| Component name | Main responsibility |

### D. Important Architectural Principles

Summarize the most important constraints and design decisions.

Do not produce additional sequence diagrams unless explicitly requested.

## 12. Redesign Existing Diagrams

When the user provides an existing Mermaid diagram:

1. Read the entire diagram.
2. Identify all nodes, edges, subgraphs, and labels.
3. Preserve all meaningful components.
4. Preserve all communication relationships.
5. Reorganize nodes into the standard layers.
6. Reduce crossing edges where possible.
7. Improve labels and grouping.
8. Validate Mermaid syntax.
9. Return the complete rewritten diagram.

Never remove a component just because it makes the diagram visually complicated.

## 13. Default Template

Use `references/diagram-template.md` as the structural starting point.

Adapt the template to the real architecture instead of copying all example components blindly.

## 14. Final Quality Checklist

Before returning the diagram, verify:

- [ ] All clients are represented.
- [ ] The gateway is correctly identified.
- [ ] All domain services are represented.
- [ ] Background workers are clearly identified.
- [ ] Infrastructure is grouped together.
- [ ] External APIs are represented.
- [ ] Shared contracts are separated from runtime services.
- [ ] All arrows represent real dependencies.
- [ ] Synchronous and asynchronous flows are distinguishable.
- [ ] Database schemas and storage buckets are accurate.
- [ ] Mermaid node IDs are unique.
- [ ] Diagram is readable and not unnecessarily complex.

The final result should look like a professional software architecture diagram, not a random collection of connected boxes.