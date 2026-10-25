import { useState } from 'react';

import type { StationView } from '@/api/production.api';
import { Avatar, Button, ConnectionBadge } from '@/components/ui';
import { clockLines } from '@/features/production/normClock';
import { printerLine } from '@/features/production/printerLine';
import { stationKindLabel } from '@/features/production/stageLabels';
import { StationLoginModal } from '@/features/workplace/StationLoginModal';
import { PlanLine } from '@/features/workplace/PlanLine';
import { StationOccupiedModal } from '@/features/workplace/StationOccupiedModal';

import { StationCabinet } from './StationCabinet';
import { useBadgeSeat } from './useBadgeSeat';
import { stationBeatKind, useStationBeat } from './useStationBeat';

interface StationHeaderProps {
    code: string;
    view: StationView;
    /** The station's `/ws` channel holds its topic (opened by StationApp, «СК-9a»). */
    isLive: boolean;
    /** State of the station query itself, for the badge: a failed poll is «Немає зв'язку». */
    isError: boolean;
    updatedAt: number | undefined;
}

/**
 * The table, and whoever is standing at it.
 *
 * The person is the header's subject, not the table: every scan below is
 * credited to the name drawn here, and a worker who took over a table without
 * scanning its QR must be able to see from the aisle that it still carries
 * somebody else — or nobody.
 *
 * Initials only, never the photograph. The photo route answers a signed-in
 * worker, and a station holds nothing but the kiosk cookie: every face would
 * be a 401 and then the initials anyway, one failed request per repaint.
 */
export default function StationHeader({
    code,
    view,
    isLive,
    isError,
    updatedAt,
}: StationHeaderProps) {
    const kind = stationKindLabel(view.workplace.station_kind);
    const bound = view.binding;
    // «З-5b»: the way in for a person whose phone is in a locker. Offered
    // whoever holds the table — an occupied table is the login's own question.
    const [loginOpen, setLoginOpen] = useState(false);
    // «Т-2a»: whose cabinet is open. Held as the person's id, not a flag, so a
    // seat change closes it by itself — the next person never inherits the
    // previous one's panel.
    const [cabinetFor, setCabinetFor] = useState<number | null>(null);
    const cabinetOpen = bound !== null && cabinetFor === bound.worker_id;
    // «Т-1»: a badge on this table's scanner seats its person and opens
    // their cabinet; the same badge again only reopens it.
    const badge = useBadgeSeat({ code, onSeated: setCabinetFor });
    // «Т-2b»: on a tablet, the page is also the tablet's row on «Пристрої»;
    // «О-4b»: on a PC, it is the PC's table there, and «Перенести» lands here.
    useStationBeat(stationBeatKind(), code, view.tablet_command_waiting);

    return (
        <header className="flex flex-wrap items-center gap-x-8 gap-y-3 border-b border-line pb-3">
            <div className="min-w-0">
                {kind && <span className="overline">{kind}</span>}
                <h1 className="text-2xl font-semibold tracking-tight text-ink">
                    {view.workplace.label_uk}
                </h1>
                {/* Who may take this table («О-4»), when a foreman has narrowed
                    it. Drawn beside the table's name rather than beside the
                    person: it is a fact about the bench, and it must be legible
                    to whoever is walking up to an empty one. An open table says
                    nothing — a notice on every table in the hall is a notice
                    nobody reads. */}
                {view.allowed_posts_labels.length > 0 && (
                    <p className="text-lg text-ink-muted">
                        {`Стіл для: ${view.allowed_posts_labels.join(', ')}`}
                    </p>
                )}
            </div>

            <div className="flex min-w-0 flex-1 items-center gap-4">
                {bound ? (
                    <>
                        <Avatar name={bound.full_name} size="lg" />
                        <div className="min-w-0">
                            <p className="truncate text-3xl font-semibold text-ink">
                                {bound.full_name}
                            </p>
                            {bound.post_label && (
                                <p className="truncate text-lg text-ink-muted">
                                    {bound.post_label}
                                </p>
                            )}
                            {/* «У-5»: the seated person's norm, counted down —
                                read from the aisle, so one line, no money. */}
                            {view.norm_clock && (
                                <p className="truncate text-lg font-semibold tnum text-ink">
                                    {clockLines(view.norm_clock, false).main}
                                </p>
                            )}
                        </div>
                    </>
                ) : (
                    <div className="flex min-w-0 flex-col gap-3">
                        <p className="text-2xl font-semibold text-warning">
                            Стіл вільний — відскануйте свій бейдж або QR стола телефоном
                        </p>
                        {/* «И-6d»: whom today's plan puts here, before anybody
                            sits — the name a stranger reads before he scans. */}
                        {view.plan && <PlanLine plan={view.plan} photos={false} size="wall" />}
                    </div>
                )}
            </div>

            {bound && (
                <Button size="lg" onClick={() => setCabinetFor(bound.worker_id)}>
                    Мій кабінет
                </Button>
            )}

            {/* «КЯ-7»: the first of the two steps; the holder's badge is
                the second, so a passer-by's tap frees nothing. */}
            {bound && (
                <Button variant="secondary" size="lg" onClick={badge.askRelease}>
                    Звільнити стіл
                </Button>
            )}

            <Button variant="secondary" size="lg" onClick={() => setLoginOpen(true)}>
                Увійти паролем
            </Button>

            <ConnectionBadge isLive={isLive} isError={isError} updatedAt={updatedAt} />

            {/* Which machine this table prints on, and — when it will not
                print — which cable to check. Only an assembly table has one;
                the server sends nothing for a table that mints nothing, so a
                welder is not shown a printer he has no button for. */}
            {view.printer && (
                <p
                    className={`basis-full text-lg ${view.printer.state === 'ok' ? 'text-ink-muted' : 'font-semibold text-warning'}`}
                >
                    {printerLine(view.printer)}
                </p>
            )}

            {badge.release && (
                <div
                    role="status"
                    className="flex basis-full flex-wrap items-center gap-x-6 gap-y-2 rounded-2xl bg-warning/10 px-4 py-3"
                >
                    <div className="min-w-0 flex-1">
                        <p className="text-2xl font-semibold text-warning">{badge.release.text}</p>
                        <p className="text-lg text-ink-muted">
                            Без бейджа: «Звільнити стіл» на телефоні або в панелі
                        </p>
                    </div>
                    <Button variant="secondary" size="lg" onClick={badge.cancelRelease}>
                        Не звільняти
                    </Button>
                </div>
            )}

            {badge.notice && (
                <p role="alert" className="basis-full text-lg font-semibold text-danger">
                    {badge.notice}
                </p>
            )}

            {cabinetOpen && (
                <StationCabinet
                    code={code}
                    view={view}
                    onClose={() => setCabinetFor(null)}
                    onAskPin={() => setLoginOpen(true)}
                />
            )}

            {badge.occupant && (
                <StationOccupiedModal
                    isOpen
                    tableLabel={view.workplace.label_uk}
                    occupant={badge.occupant}
                    occupantChanged={badge.occupantChanged}
                    pending={badge.pending}
                    onCancel={badge.cancel}
                    onDisplace={badge.displace}
                />
            )}

            <StationLoginModal
                isOpen={loginOpen}
                onClose={() => setLoginOpen(false)}
                code={code}
                tableLabel={view.workplace.label_uk}
            />
        </header>
    );
}
