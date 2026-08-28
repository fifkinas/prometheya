import { useState } from 'react';
import { Printer, SlidersHorizontal, TrendingDown, TrendingUp } from 'lucide-react';

import { useLogout } from '@/features/auth/hooks/useLogout';
import MyProfileModal from '@/features/profile/MyProfileModal';
import type { WorkerStats } from '@/api/stats.api';
import { Badge, Button, StatCard, ThemeToggleButton } from '@/components/ui';
import { ShiftToday } from './ShiftToday';

interface DashboardProps {
    workerName: string;
    workerNumber: string;
    stats: WorkerStats | null;
    onPrintClick: () => void;
    /**
     * The best panel this session may open — «Панель керування» for the
     * director, «Панель бригадира» for a senior. Absent for an ordinary
     * worker, and then no such control exists on the screen.
     */
    panelAction?: { label: string; onClick: () => void };
}

/**
 * A worker's personal cabinet on their own phone.
 *
 * Every class this screen used to reference — dashboard-view, stat-card,
 * code-badge, welcome-subtext — existed in no stylesheet, so the whole page
 * rendered as unstyled text on a black background. Rebuilt on the shared
 * primitives and semantic tokens, so it follows the theme like everything else.
 *
 * The hero used to be «Етикеток за сьогодні», and every counter on the screen
 * measured the same thing: labels that came off a printer. Nobody at a machine
 * is asking that. The shift now leads — hours credited, pieces made, and
 * whether anyone has marked the person at all (`ShiftToday`) — and the label
 * counters stay below it, at ordinary size, under a heading that says what
 * they count.
 */

function Trend({ value }: { value: number }) {
    const up = value > 0;
    return (
        <Badge tone={up ? 'success' : 'danger'} size="sm">
            {up ? (
                <TrendingUp size={12} aria-hidden="true" />
            ) : (
                <TrendingDown size={12} aria-hidden="true" />
            )}
            {Math.abs(value)}%
        </Badge>
    );
}

const trendBadge = (value: number | null | undefined) =>
    value == null ? undefined : <Trend value={value} />;

/** The backend substitutes the string "-" for a zero count — render it as a dash. */
const displayCount = (value: number | string | undefined): number | string =>
    value === undefined || value === '-' ? '—' : value;

export function Dashboard({
    workerName,
    workerNumber,
    stats,
    onPrintClick,
    panelAction,
}: DashboardProps) {
    const logout = useLogout();
    const [profileOpen, setProfileOpen] = useState(false);

    // Was a two-tap button that silently re-armed itself after 3 seconds:
    // tapping once and looking away left no trace of what had happened.
    const handleLogout = () =>
        void logout({
            title: 'Вийти з акаунта?',
            message: 'Щоб зайти знову, знадобиться QR-код на планшеті.',
            confirmLabel: 'Вийти',
            danger: true,
        });

    return (
        <div className="flex min-h-screen w-full flex-col gap-5 bg-canvas p-5 pb-8">
            <header className="flex items-start justify-between gap-3 pt-2">
                <div className="min-w-0">
                    <p className="overline">З поверненням,</p>
                    <h1 className="mt-1 truncate text-2xl font-semibold tracking-tight text-ink">
                        {workerName}
                    </h1>
                    <Badge tone="accent" className="mt-3">
                        Табельний № {workerNumber}
                    </Badge>
                </div>
                <ThemeToggleButton />
            </header>

            {stats?.work && <ShiftToday work={stats.work} />}

            <section className="flex flex-col gap-4" aria-label="Друк етикеток">
                <h2 className="overline text-ink-muted">Друк етикеток</h2>

                <StatCard
                    label="Етикеток за сьогодні"
                    value={displayCount(stats?.today)}
                    hint={trendBadge(stats?.trends?.vs_last_active)}
                />

                <div className="grid grid-cols-2 gap-4">
                    <StatCard label="Минула зміна" value={displayCount(stats?.last_active)} />
                    <StatCard
                        label="Середнє (7 днів)"
                        value={displayCount(stats?.week_avg)}
                        hint={trendBadge(stats?.trends?.vs_week_avg)}
                    />
                </div>
            </section>

            {/* The one thing this screen exists for — thumb-sized and pinned
                to the bottom, where a hand holding a phone actually reaches. */}
            <div className="mt-auto flex flex-col items-center gap-3 pt-6">
                {/* Above the print button, not among the ghost links below it:
                    for the person who holds a panel this is the way back to
                    their actual work, and it must not hide between
                    «Мій профіль» and «Вийти». */}
                {panelAction && (
                    <Button size="lg" variant="secondary" onClick={panelAction.onClick}>
                        <SlidersHorizontal size={16} aria-hidden="true" />
                        {panelAction.label}
                    </Button>
                )}
                <Button size="xl" onClick={onPrintClick}>
                    <Printer size={20} aria-hidden="true" />
                    Друк етикетки
                </Button>
                {/* Beside «Вийти», because the two are asked in one breath:
                    somebody who suspects their number was used from a phone
                    they do not own reaches for the way out first. This is the
                    only screen a worker with no rights ever sees, so if the
                    device list is not here, it is nowhere for most of the
                    plant. */}
                <Button variant="ghost" size="sm" onClick={() => setProfileOpen(true)}>
                    Мій профіль
                </Button>
                <Button variant="ghost" size="sm" onClick={handleLogout}>
                    Вийти з акаунта
                </Button>
            </div>

            {profileOpen && <MyProfileModal onClose={() => setProfileOpen(false)} />}
        </div>
    );
}
