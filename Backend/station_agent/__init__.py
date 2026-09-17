"""The print agent that runs on a station PC, kept in the repository it serves.

Batch «М», item «М-2». Nothing in the backend imports this package: the file is
copied to a shop-floor mini-PC and run by systemd there. It lives here so the
protocol and its only client are edited together, and so the backend suite can
import `station_agent.agent` and hold the client to the server's contract.
"""
