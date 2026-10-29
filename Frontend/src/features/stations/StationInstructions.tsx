import { useEffect, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';

import { instructionsApi } from '@/api/instructions.api';
import type { StationView } from '@/api/production.api';
import { instructionKeys } from '@/api/queryKeys';
import { Skeleton } from '@/components/ui';
import { InstructionDetail } from '@/features/instructions/InstructionDetail';
import { stationPostCodes } from '@/features/instructions/instructionLabels';
import { InstructionRows } from '@/features/instructions/InstructionRows';

import { StationButton } from './StationButton';
import { stationErrorText } from './stationErrors';
import { STATION_SCROLL } from './stationStyles';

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
 * The station's instructions («З-11»), read-only, as a sheet over the right
 * edge since «СК-17» (29.10.2026).
 *
 * They used to take a column beside the work, and on one screen that column
 * was the work's: the scan tile and the actions are what the table is for.
 * So the instructions are a tab on the right edge, «Інструкції», vertically
 * centred where a hand finds it without looking; it opens a sheet that
 * scrolls inside itself (the page never does), and a tap anywhere outside or
 * «Закрити» puts it away. Closed, it asks the server nothing — the list is
 * mounted with the sheet.
 *
 * Nothing is remembered between openings any more: a sheet over the work that
 * reopened by itself after a Chromium restart would cover the scan tile of
 * the next person at the table.
 *
 * The list, the open instruction and the markdown come from the server with
 * the station's kiosk cookie (the instructions reader accepts it on the LAN).
 * This module and the two it borrows from `features/instructions` are in the
 * station's precached code; only the markdown renderer and the 3D viewer are
 * fetched when first opened, and each falls back to words if it cannot be.
 */
export default function StationInstructions({ view }: { view: StationView }) {
    const [open, setOpen] = useState(false);
    const sheet = useRef<HTMLElement>(null);
    const tab = useRef<HTMLButtonElement>(null);

    // A tap outside closes it. pointerdown rather than click, so the same tap
    // that closes the sheet is not also a press on whatever it uncovers.
    useEffect(() => {
        if (!open) return;
        const onDown = (event: PointerEvent) => {
            const target = event.target as Node | null;
            if (!target) return;
            if (sheet.current?.contains(target) || tab.current?.contains(target)) return;
            setOpen(false);
        };
        document.addEventListener('pointerdown', onDown);
        return () => document.removeEventListener('pointerdown', onDown);
    }, [open]);

    return (
        <>
            <button
                ref={tab}
                type="button"
                aria-expanded={open}
                aria-controls="station-instructions"
                onClick={() => setOpen((now) => !now)}
                className="fixed right-0 top-1/2 z-30 min-w-11 -translate-y-1/2 rounded-l-md border border-r-0 border-line-strong bg-surface px-2 py-[2.5vmin] text-st-body font-semibold text-ink [writing-mode:vertical-rl] hover:bg-surface-hover"
            >
                Інструкції
            </button>
            {open && (
                <aside
                    id="station-instructions"
                    ref={sheet}
                    aria-label="Інструкції"
                    className="fixed inset-y-0 right-0 z-40 flex w-[min(40rem,92vw)] flex-col border-l border-line bg-surface shadow-3"
                >
                    <div className="flex shrink-0 items-center justify-between gap-4 border-b border-line px-[2.5vmin] py-[1.5vmin]">
                        <h2 className="text-st-header font-semibold text-ink">Інструкції</h2>
                        <StationButton size="header" onClick={() => setOpen(false)}>
                            Закрити
                        </StationButton>
                    </div>
                    <div className={`flex-1 px-[2.5vmin] py-[2vmin] ${STATION_SCROLL}`}>
                        <StationInstructionList view={view} />
                    </div>
                </aside>
            )}
        </>
    );
}
