# Hik-Connect

How the plant's staff is mirrored into the Hik-Connect for Teams portal that runs the face
terminal at the door. The ERP holds who works here. Every ten minutes, and right after an HR
save, a role change or a photo save, the reconciler (`Backend/services/hik_sync.py`) brings the portal into line:

- a person who should be able to walk in is added, or adopted when the Excel bridge already put
  them there with the ERP's own code `E%07d`;
- their name is kept as surname + given name, with no patronymic;
- they are put into the department picked on the card, and that is the grant: the access level
  sits on the department (amendment I, H-1), and the run reads which one before anybody is added;
- their face follows the ERP photo;
- a person who should not walk in any more loses the door, and nobody is ever deleted.

The API contract lives in `Backend/services/hik_api.py` alone. Until «ХК-2» fills it from the
guide, every operation except the token call raises `HikContractPending`. Written for «ХК-1»
(17.10.2026); «ХК-5» completes this page: the setup, the card, the bulk import by Excel + ZIP,
the faults.

## «Що ніколи не робиться» — what the sync never does

The design's §8. Each rule is held in the code, and a test shows it.

- **It never deletes a Hik person.** Only the access goes, by one of two ways: the effective
  period ending yesterday when the person carries one, else a move to the «Архів» department
  picked on the card. With neither, the person fails with «немає способу зняти доступ: потрібен
  підрозділ «Архів» або термін дії особи» and is never recorded as revoked. The person and the
  face stay in the portal. The gateway's vocabulary has no delete at all
  (`test_the_vocabulary_has_no_delete_and_no_apply`).
- **It never grants a level to a person.** The level is the department's; a person-level grant
  would outlive the move to «Архів» and keep a leaver's door open. Unassigning a personal level is
  not a way either: under a department's level it takes nothing away
  (`test_a_personal_level_is_never_a_way_to_take_the_door`). A personal level the list shows on
  somebody is recorded on the row (`hik_persons.access_level_id`, observed, never set).
- **It never calls a door taken before it knows how.** Until the read side reports whether a
  person carries an effective period (`hik_api.REVOKE_WAY_KNOWN`, the probe), a leaver's row stays
  `pending` with «спосіб визначить проба» and the card counts them — never `revoked` on a guess,
  never `failed` for a way nobody looked for.
- **Every taken door is checked again.** Each run reads the list and puts a `revoked` person found
  back in a level-bearing department with an open period to `pending`, with «Hik-Connect: доступ
  знову відкрито порталом — знімаю (ПІБ)», and takes the door again in the same run.
- **It never creates, renames or deletes departments or access levels.** It changes only a
  person's membership and period. The owner creates «Архів» by hand, and the ERP only reads its
  id. In the portal, deleting a department deletes its persons.
- **It never calls anything like «Apply (Initial)».** That wipes a terminal.
- **It never overwrites a face it did not upload while the ERP photo is unchanged.** A face
  enrolled at the terminal or imported by the bridge stays until HR saves a newer photo. A photo
  removed on the site takes nothing from the portal.
- **It refuses under `QUARANTINE=1`.** The standby box sends nothing.
- **A second run cannot start while one holds the lock.** A wake that finds the lock asks the
  running one to go round once more.
- **Every act is idempotent, and committed as it lands.** Each write that reached the portal is
  committed with its journal line before the next is sent, so a refusal further down undoes
  nothing the portal already did, and a re-run never does it twice.
- **A write whose answer never came is never resent blind.** A timeout after the request left, or
  a 5xx on a write, may mean it was done: the person fails with «портал не відповів; наступна
  звірка спочатку прочитає список», off the ladder, and the next list decides — found by code, or
  by the name it sent on a platform that keeps its own codes, else added again. A connect that
  never left is retried as before.
- **A list that lost too many people is not believed.** More than max(5, 10 %) of the persons
  known to be in the portal missing from one list is a fault: nobody is marked absent, nobody is
  added from it, and the run ends `outage` with the count. At or under the line the usual
  `absent` → re-add path runs.
- **A refusal never delays taking a door away.** The retry ladder holds back adds and renames,
  but a revoke is tried on every run. A person one list missed keeps their platform id, so the
  door is taken the run they reappear, and they are never recorded as a stranger.
- **Doors are taken before anybody is added.** The revoke walk runs before the desired walk, so
  an outage or a pending operation while adding or renaming cannot leave a leaver's door open. A
  way of taking a door that is still pending stops only the revocations, the hires still get in
  (`test_an_add_still_pending_never_keeps_a_leavers_door_open`).
- **It never guesses an endpoint.** An operation the guide has not been read for raises
  `HikContractPending` by its name, and the run stops on it without failing anybody.
- **No secret leaves in a portal sentence.** The keys and every token are replaced by «***» in a
  refusal's message before it reaches the card, the journal or the log; an `areaDomain` without
  `https://` is refused before the token is sent there.
- **The suite never reaches the Hik cloud.** The plant's keys are in the container's `.env`.
  `conftest.no_outbound_hik` hands every test the in-memory portal `tests/hik_fake.py`.
