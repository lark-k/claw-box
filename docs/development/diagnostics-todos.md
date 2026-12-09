# Diagnostics TODOs

- Make the recovery event and outage status durable together. A process crash between persisting those two changes can omit or duplicate the recovery summary.
- Persist producer overflow counts across producer exit. The box reports those counts after a successful handoff, so a producer that exits first may leave its last overflow visible only in the rate-limited journal.
