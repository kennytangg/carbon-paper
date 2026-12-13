"""
Replicated, signed, tamper-evident blind ledger.

Raft (raft.py) orders client requests across replicas and survives crash faults of a
minority. The blind protocol state machine (blind_sm.py) verifies an Ed25519 signature
on every request, enforces seal / commit / reveal rules, and links accepted entries in
a SHA-256 hash chain. The auditor (audit.py) catches what Raft cannot: an operator who
edits entry content on one replica's disk.
"""
