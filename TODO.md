# Backlog

- [ ] **Pre-fill the label counter from print logs on repeat scans.** When a worker scans the QR a second time in a day, the "start printing from" number should come from the print logs (how many labels they already printed today), computed automatically. *Note: this looks already implemented — `send_auth_success` pushes `today_prints` to the tablet and `useTabletCore.ts` uses `today_prints[role]` to pre-fill the counter. Verify on the tablet and tick this off.*
