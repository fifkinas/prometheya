import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';

import { instructionsApi } from '@/api/instructions.api';
import type { StationView } from '@/api/production.api';
import { instructionKeys } from '@/api/queryKeys';
import { Collapsible, Skeleton } from '@/components/ui';
import { InstructionDetail } from '@/features/instructions/InstructionDetail';
import { stationPostCodes } from '@/features/instructions/instructionLabels';
import { InstructionRows } from '@/features/instructions/InstructionRows';

import { stationErrorText } from './stationErrors';

/**
 * How long the list is trusted. It changes when a director publishes
 * something, not with every scan, so the 30-second station poll must not drag
 * it along; a drawer opened later than this asks again.
 */
const LIST_STALE_MS = 5 * 60_000;

/**
 * What the table's own instructions are: the current article's first, then
 * the trade's (the posts that work at a table of this kind, see
 * `stationPostCodes`), each in the director's order and none twice.
 *
 * The trade half is the instructions filed under a post and no article. One
 * filed under a post AND an article is about that article, so it reaches the
 * table through the article half or not at all: a welders' note for 8S4P has
 * no business at a table welding 4S2P. With no current article set the table
 * still shows its trade's general instructions (review of 11.09.2026: the
 * first filter compared against a null article and dropped them all).
 */
function StationInstructionList({ view }: { view: StationView }) {
    const [openId, setOpenId] = useState<number | null>(null);

    // The whole published list, filtered here: one request answers both
    // halves, where the server's filters would take one per post and one for
    // the article. It carries no bodies.
    const list = useQuery({
        queryKey: instructionKeys.list(),
        queryFn: () => instructionsApi.list(),
        staleTime: LIST_STALE_MS,
    });

    if (openId !== null) {
        return <InstructionDetail id={openId} onBack={() => setOpenId(null)} station />;
    }

    if (list.isPending) return <Skeleton lines={3} />;

    if (list.isError) {
        return (
            <p role="alert" className="text-base font-semibold text-danger">
                {stationErrorText(list.error)}
            </p>
        );
    }

    const batteryId = view.current_battery?.id ?? null;
    const posts = stationPostCodes(view.workplace.station_kind);
    const forArticle =
        batteryId === null ? [] : list.data.filter((item) => item.battery_id === batteryId);
    const forTrade = list.data.filter(
        (item) =>
            item.spec_code !== null && posts.includes(item.spec_code) && item.battery_id === null,
    );

    return (
        <InstructionRows
            items={[...forArticle, ...forTrade]}
            onOpen={setOpenId}
            emptyTitle="Для цього столу інструкцій ще немає"
        />
    );
}

/**
 * The station's instructions drawer («З-11», the slot «З-6» left beside the
 * work area), read-only.
 *
 * Folded by default and remembered per table: the scan feedback is what the
 * screen is for, and a table whose worker keeps the drawer open finds it open
 * after a Chromium restart. Folded, it asks the server nothing — the kit
 * `Collapsible` unmounts its body.
 *
 * The list, the open instruction and the markdown come from the server with
 * the station's kiosk cookie (the instructions reader accepts it on the LAN).
 * This module and the two it borrows from `features/instructions` are in the
 * station's precached code; only the markdown renderer and the 3D viewer are
 * fetched when first opened, and each falls back to words if it cannot be.
 */
export default function StationInstructions({ code, view }: { code: string; view: StationView }) {
    return (
        <aside aria-label="Інструкції" className="flex min-w-0 flex-col lg:w-[28rem] lg:shrink-0">
            <Collapsible title="Інструкції" storageKey={`station_instructions_${code}`}>
                <StationInstructionList view={view} />
            </Collapsible>
        </aside>
    );
}
