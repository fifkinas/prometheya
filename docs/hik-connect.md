# Hik-Connect

How the plant's staff is mirrored into the Hik-Connect for Teams portal that runs the face
terminal at the door. The ERP holds who works here. Every ten minutes, and right after an HR
save or a photo save, the reconciler (`Backend/services/hik_sync.py`) brings the portal into line:

- a person who should be able to walk in is added, or adopted when the Excel bridge already put
  them there with the ERP's own code `E%07d`;
- their name is kept as surname + given name, with no patronymic;
- they get the default access level;
- their face follows the ERP photo;
- a person who should not walk in any more loses the door, and nobody is ever deleted.

The API contract lives in `Backend/services/hik_api.py` alone. Until «ХК-2» fills it from the
guide, every operation except the token call raises `HikContractPending`. Written for «ХК-1»
(17.10.2026); «ХК-5» completes this page: the setup, the card, the bulk import by Excel + ZIP,
the faults.

## «Що ніколи не робиться» — what the sync never does

The design's §8. Each rule is held in the code, and a test shows it.

- **It never deletes a Hik person.** Only the access goes: by the effective period ending
  yesterday, else by a move to the «Архів» department picked on the card, else by unassigning the
  person's own level when the list shows one on them. The person and the face stay in the portal.
  The gateway's vocabulary has no delete at all (`test_the_vocabulary_has_no_delete_and_no_apply`).
- **It never creates, renames or deletes departments or access levels.** It changes only a
  person's membership and level. The owner creates «Архів» by hand, and the ERP only reads its id.
  In the portal, deleting a department deletes its persons.
- **It never calls anything like «Apply (Initial)».** That wipes a terminal.
- **It never overwrites a face it did not upload while the ERP photo is unchanged.** A face
  enrolled at the terminal or imported by the bridge stays until HR saves a newer photo. A photo
  removed on the site takes nothing from the portal.
- **It refuses under `QUARANTINE=1`.** The standby box sends nothing.
- **A second run cannot start while one holds the lock.** A wake that finds the lock asks the
  running one to go round once more.
- **Every act is idempotent.** A re-run after a crash does the rest, never anything twice. A grant
  the portal refused after the add is granted on the next run without a second add.
- **A refusal never delays taking a door away.** The retry ladder holds back adds and renames,
  but a revoke is tried on every run. A person one list missed keeps their platform id, so the
  door is taken the run they reappear, and they are never recorded as a stranger.
- **Doors are taken before anybody is added.** The revoke walk runs before the desired walk, so
  an outage or a pending operation while adding or renaming cannot leave a leaver's door open. A
  way of taking a door that is still pending stops only the revocations, the hires still get in
  (`test_an_add_still_pending_never_keeps_a_leavers_door_open`).
- **It never guesses an endpoint.** An operation the guide has not been read for raises
  `HikContractPending` by its name, and the run stops on it without failing anybody.
- **The suite never reaches the Hik cloud.** The plant's keys are in the container's `.env`.
  `conftest.no_outbound_hik` hands every test the in-memory portal `tests/hik_fake.py`.
