// @vitest-environment node
import { readdirSync, readFileSync } from 'node:fs';
import { join, relative, resolve, sep } from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * Whoever sits at a table is told apart by the sitting, `seat_id` («Ж-15c»).
 *
 * The person's id is null for a sitter this reader sees as «приховано», and
 * the type checker finds nothing wrong with comparing or keying by it: two
 * nulls are equal, so one masked person's cabinet, day or refusal would be
 * shown to the next. So in the folders that draw tables the id stands only
 * where this list says why. A new use either reads `seat_id` instead or adds
 * its reason here.
 */

const SRC = resolve(process.cwd(), 'src');
const FOLDERS = ['features/stations', 'features/workplace', 'MobileAuth'];
const PERSON_ID = /worker_id|person_id|personId/g;

const PHOTO = 'the photo’s address, which `workerPhotoUrl` does not build for null';
const PLANNED = 'the people of the day’s plan: a list of people, not a sitting';

/** File → how many times the id stands in it, comments included, and why it may. */
const ALLOWED: Record<string, readonly [count: number, reason: string]> = {
    'MobileAuth/MobileAuth.tsx': [3, 'the signed-in person’s own number, from their session'],
    'MobileAuth/components/TakeTableTab.tsx': [1, '«is it me», behind a null test'],
    'MobileAuth/hooks/useMyBadgeOffer.ts': [2, 'the photo of one’s own profile'],
    'features/stations/StationHeader.tsx': [1, PLANNED],
    'features/stations/StationLoginQrCard.tsx': [2, PLANNED],
    'features/stations/stationFixtures.ts': [2, 'the fixtures of the tests'],
    'features/workplace/BoundCard.tsx': [1, PHOTO],
    'features/workplace/OccupiedDialog.tsx': [1, PHOTO],
    'features/workplace/PlanLine.tsx': [2, PLANNED],
    'features/workplace/TableSeatScreen.tsx': [1, PHOTO],
    'features/workplace/WorkplaceBindScreen.tsx': [
        7,
        `«is it me» behind a null test, one’s own number from the session, and ${PHOTO}`,
    ],
    'features/workplace/tableGroups.ts': [2, 'hands the occupant on as the server sent him'],
};

function sourceFiles(dir: string, acc: string[] = []): string[] {
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
        const full = join(dir, entry.name);
        if (entry.isDirectory()) sourceFiles(full, acc);
        else if (/[.]tsx?$/.test(entry.name) && !/[.]test[.]tsx?$/.test(entry.name)) {
            acc.push(full);
        }
    }
    return acc;
}

const uses = (text: string): number => text.match(PERSON_ID)?.length ?? 0;

describe('a sitting is told apart by its own key', () => {
    it('the person’s id stands only where the list says why', () => {
        const found: Record<string, number> = {};
        for (const file of FOLDERS.flatMap((folder) => sourceFiles(join(SRC, folder)))) {
            const count = uses(readFileSync(file, 'utf8'));
            if (count > 0) found[relative(SRC, file).split(sep).join('/')] = count;
        }
        expect(found).toEqual(
            Object.fromEntries(Object.entries(ALLOWED).map(([path, [count]]) => [path, count])),
        );
    });

    it('the pattern catches the forms that shipped', () => {
        for (const said of [
            'key={view.binding?.worker_id ?? 0}',
            '{ expected_worker_id: view.binding.worker_id }',
            'previous?.person_id === personId',
            '`${binding.worker_id}@${binding.bound_at}`',
        ]) {
            expect(uses(said), said).toBeGreaterThan(0);
        }
        expect(uses('view.binding?.seat_id ?? null')).toBe(0);
    });
});
