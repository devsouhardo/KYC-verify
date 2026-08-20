"""Risk features (G3): raw inputs the decision path collects, kept separate
from the decision itself. Nothing in here ever approves or declines — it
describes a session so the aggregator can weigh it."""

from app.risk.network import client_ip, network_facts

__all__ = ["client_ip", "network_facts"]
