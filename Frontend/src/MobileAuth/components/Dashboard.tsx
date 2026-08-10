import { useAuthStore } from '@/store/useAuthStore';
import { authApi } from '@/api/authService';
import type { WorkerStats } from '@/api/stats.api';
import { Badge, Button, Card, ThemeToggleButton, useConfirm } from '@/components/ui';

interface DashboardProps {
    workerName: string;
    workerNumber: string;
    stats: WorkerStats | null;
    onPrintClick: () => void;
}

/**
 * A worker's personal cabinet on their own phone.
 *
 * Every class this screen used to reference — dashboard-view, stat-card,
 * code-badge, welcome-subtext — existed in no stylesheet, so the whole page
 * rendered as unstyled text on a black background. Rebuilt on the shared
 * primitives and semantic tokens, so it follows the theme like everything else.
 */

function Trend({ value }: { value: number | null | undefined }) {
    if (value == null) return null;
    const up = value > 0;
    return (
        <Badge tone={up ? 'success' : 'danger'} size="sm">
            {up ? '▲' : '▼'} {Math.abs(value)}%
        </Badge>
    );
}

function Stat({
    label,
    value,
    trend,
    large = false,
}: {
    label: string;
    value: React.ReactNode;
    trend?: number | null | undefined;
    large?: boolean;
}) {
    return (
        <Card padding={large ? 'lg' : 'md'} className="flex-1">
            <span className="block text-[11px] font-black uppercase tracking-wider text-ink-muted">
                {label}
            </span>
            <div className="mt-2 flex flex-wrap items-baseline gap-2">
                <span
                    className={`font-black tabular-nums leading-none text-ink ${large ? 'text-6xl' : 'text-3xl'}`}
                >
                    {value}
                </span>
                <Trend value={trend} />
            </div>
        </Card>
    );
}

export function Dashboard({ workerName, workerNumber, stats, onPrintClick }: DashboardProps) {
    const clearAuth = useAuthStore((state) => state.clearAuth);
    const confirm = useConfirm();

    const handleLogout = async () => {
        // Was a two-tap button that silently re-armed itself after 3 seconds:
        // tapping once and looking away left no trace of what had happened.
        const ok = await confirm({
            title: 'Вийти з акаунта?',
            message: 'Щоб зайти знову, знадобиться QR-код на планшеті.',
            confirmLabel: 'Вийти',
            danger: true,
        });
        if (!ok) return;

        try {
            await authApi.logout();
        } finally {
            // Local session goes even if the server never answered — otherwise
            // a network blip leaves the phone looking signed in.
            clearAuth();
        }
    };

    return (
        <div className="flex min-h-screen w-full flex-col gap-5 bg-canvas p-5 pb-8">
            <header className="flex items-start justify-between gap-3 pt-2">
                <div className="min-w-0">
                    <p className="text-xs font-black uppercase tracking-widest text-ink-muted">
                        З поверненням,
                    </p>
                    <h1 className="mt-1 truncate text-3xl font-black tracking-tight text-ink">
                        {workerName}
                    </h1>
                    <Badge tone="accent" className="mt-3">
                        Табельний № {workerNumber}
                    </Badge>
                </div>
                <ThemeToggleButton />
            </header>

            <Stat
                label="Етикеток за сьогодні"
                value={stats?.today ?? '—'}
                trend={stats?.trends?.vs_last_active}
                large
            />

            <div className="flex gap-4">
                <Stat label="Минула зміна" value={stats?.last_active ?? '—'} />
                <Stat
                    label="Середнє (7 днів)"
                    value={stats?.week_avg ?? '—'}
                    trend={stats?.trends?.vs_week_avg}
                />
            </div>

            {/* The one thing this screen exists for — thumb-sized and pinned
                to the bottom, where a hand holding a phone actually reaches. */}
            <div className="mt-auto flex flex-col items-center gap-3 pt-6">
                <Button size="xl" onClick={onPrintClick}>
                    🖨 Друк етикетки
                </Button>
                <Button variant="ghost" size="sm" onClick={handleLogout}>
                    Вийти з акаунта
                </Button>
            </div>
        </div>
    );
}
