# backend/app/world_model/m2_16/integration/__init__.py
"""M2.16 Integration Layer - public contracts and ports.

Per FP5-FP10 of task5-integration-contract.md:
- contracts: SuggestionContract, InterventionContract, PreviewResult, CommitReceipt
- ports: SimulationIntegrationPort (Protocol)

This package defines the "public language" between Narrative and Simulation layers.
No dependencies on Narrative, Simulation, or database.
"""