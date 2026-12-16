# Practice Desk — High-Level Design (HLD)

This directory documents the system architecture, multi-tenant isolation model, production scaling assumptions, reliability controls, and cost/performance trade-offs for **Practice Desk**.

## Contents

- [System Architecture](system-architecture.md) — End-to-end architecture diagram across upload, async extraction/OCR, indexing, search/RAG, chat, and citation evidence viewing with explicit firm and client workspace boundaries.
- [Scaling & Reliability Design](scaling-and-reliability.md) — Capacity assumptions for thousands of accountants, independent component scaling, backlog/latency signals, fair tenant OCR limits, dependency failure handling, and cost trade-offs.
- [Security & Multi-Tenancy](security-and-multitenancy.md) — Tenant boundary enforcement, authentication, upload sanitization, and data-as-untrusted-input safeguards.
- [Mermaid Architecture Diagram](diagrams/architecture.mmd) — Standalone Mermaid source for the system architecture.
