# ADR 0001: Modular monolith with independent workers

Status: Accepted as Phase 0 design baseline, 2026-12-07.

Context: Five contract modules share core order, document, shipment, and audit data. The 49-hour planned engineering effort and one verification server make distributed service ownership costly.

Decision: Use one FastAPI codebase with domain modules, PostgreSQL, Redis/Celery workers, and protocol simulators in separate test processes. Keep clear package and database ownership. Deploy worker replicas independently as measured load requires.

Consequences: Simpler transactions, deployment, and traceability. Domain coupling must be controlled through service interfaces and tests. Revisit only if measured scale or independent lifecycle needs justify separation.
