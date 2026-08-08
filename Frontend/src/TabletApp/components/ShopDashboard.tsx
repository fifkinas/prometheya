import { useQuery } from '@tanstack/react-query';
import { useEffect, useMemo, useState } from 'react';
import { publicApi } from '@/api/public.api';
import { publicKeys } from '@/api/queryKeys';

/**
 * The wall clock, isolated on purpose.
 *
 * It ticks every second, and it used to sit in `ShopDashboard`'s own state —
 * so once a second the whole TV screen re-rendered: the leaderboard, every
 * shift row, the countdown. A component that owns the ticking state re-renders
 * alone, and the rest of the screen only redraws when the data actually changes.
 */
function ShopClock() {
    const [now, setNow] = useState(() => new Date());

    useEffect(() => {
        const timer = setInterval(() => setNow(new Date()), 1000);
        return () => clearInterval(timer);
    }, []);

    return (
        <span className="text-7xl font-black text-accent-text tracking-tighter">
            {now.toLocaleTimeString('uk-UA', { hour: '2-digit', minute: '2-digit', second: '2-digit' })}
        </span>
    );
}

/** Same reasoning as ShopClock: minute-resolution, so it ticks once a minute. */
function ShiftCountdown() {
    const [now, setNow] = useState(() => new Date());

    useEffect(() => {
        const timer = setInterval(() => setNow(new Date()), 30_000);
        return () => clearInterval(timer);
    }, []);

    const end = new Date(now);
    end.setHours(18, 0, 0, 0);
    if (now >= end) return <>00:00</>;

    const diff = end.getTime() - now.getTime();
    const h = Math.floor(diff / (1000 * 60 * 60));
    const m = Math.floor((diff / (1000 * 60)) % 60);
    return <>{`${h}г ${m}хв`}</>;
}

export default function ShopDashboard() {
    // The TV calls the public routes: they return only a name and a counter.
    // A hardcoded admin-code used to sit here, which shipped in the bundle
    // and gave full API access to anyone who opened DevTools.
    const { data: leaderboard = [] } = useQuery({
        queryKey: publicKeys.leaderboard(),
        queryFn: () => publicApi.getLeaderboard(),
        refetchInterval: 15000,
    });

    const { data: liveShifts = [] } = useQuery({
        queryKey: publicKeys.liveShifts(),
        queryFn: () => publicApi.getLiveShifts(),
        refetchInterval: 15000,
    });

    // Sorted inside useMemo and on a copy: .sort() mutates the array in place,
    // and this is the very object sitting in the React Query cache.
    const topWorkers = useMemo(
        () => [...leaderboard].sort((a, b) => b.today_total - a.today_total).slice(0, 5),
        [leaderboard]
    );
    const activeShifts = useMemo(
        () => liveShifts.filter((s) => s.status !== 'closed' && s.status !== 'exported'),
        [liveShifts],
    );

    // Work out the shop's overall status (the traffic light)
    const getFactoryStatus = () => {
        // Tokens rather than raw Tailwind palette: otherwise the traffic light does not
        // change with the theme and "green" here differs from green everywhere else.
        if (activeShifts.length > 0) return { text: "ВИРОБНИЦТВО АКТИВНЕ", color: "bg-success", glow: "shadow-success/50" };
        return { text: "ЗМІНУ ЗАКРИТО", color: "bg-danger", glow: "shadow-danger/50" };
    };

    const status = getFactoryStatus();

    return (
        <div className="min-h-screen bg-canvas text-ink font-sans overflow-hidden flex flex-col p-8">

            {/* HEADER: clock and traffic light */}
            <header className="flex justify-between items-center mb-10 bg-canvas p-6 rounded-3xl border border-surface shadow-2xl">
                <div className="flex flex-col">
                    <span className="text-ink-muted text-2xl font-bold uppercase tracking-widest">Prometheya | Дашборд Цеху</span>
                    <ShopClock />
                </div>

                {/* Traffic light */}
                <div className={`flex items-center gap-6 px-10 py-6 rounded-2xl ${status.color} ${status.glow} shadow-[0_0_50px_rgba(0,0,0,0.5)] border-2`}>
                    <div className={`w-12 h-12 rounded-full ${status.color} shadow-[0_0_30px_currentColor] animate-pulse`}></div>
                    <h1 className={`text-4xl font-black tracking-widest ${status.color.replace('bg-', 'text-')}`}>
                        {status.text}
                    </h1>
                </div>
            </header>

            <div className="flex gap-8 flex-1">

                {/* LEFT COLUMN: leaderboard (top 5) */}
                <div className="flex-1 bg-canvas rounded-3xl border border-surface p-8 shadow-2xl flex flex-col">
                    <h2 className="text-3xl font-black text-ink uppercase tracking-wider mb-8 flex items-center gap-4">
                        🏆 Лідери дня (Друк)
                    </h2>

                    <div className="flex flex-col gap-6 flex-1">
                        {/* Keyed by name: the public leaderboard row deliberately
                            carries no id — it is the one payload the TV in the
                            shop can read without a session — so `worker.id` was
                            always undefined and React fell back to the index. */}
                        {topWorkers.map((worker, index) => (
                            <div key={worker.full_name} className="flex items-center justify-between bg-surface p-6 rounded-2xl border border-line-strong">
                                <div className="flex items-center gap-6">
                                    <div className="w-16 h-16 rounded-full bg-line-strong flex items-center justify-center text-3xl font-black text-accent-text">
                                        #{index + 1}
                                    </div>
                                    <div>
                                        <h3 className="text-3xl font-bold text-ink uppercase">{worker.full_name}</h3>
                                    </div>
                                </div>
                                <div className="text-6xl font-black text-accent-text">
                                    {worker.today_total} <span className="text-2xl text-ink-subtle">шт</span>
                                </div>
                            </div>
                        ))}
                        {topWorkers.length === 0 && (
                            <div className="text-ink-subtle text-2xl font-bold text-center mt-5">Немає даних за сьогодні</div>
                        )}
                    </div>
                </div>

                {/* RIGHT COLUMN: crew status and plan */}
                <div className="w-1/3 flex flex-col gap-8">

                    {/* Active foremen */}
                    <div className="bg-canvas rounded-3xl border border-surface p-8 shadow-2xl flex-1">
                        <h2 className="text-3xl font-black text-ink uppercase tracking-wider mb-8">
                            👷 На зміні
                        </h2>
                        <div className="flex flex-col gap-4">
                            {activeShifts.length > 0 ? activeShifts.map((shift) => (
                                // The public route deliberately does not return the foreman's id,
                                // so the key is the name -- this used to be shift.foreman_id,
                                // which was never in this response.
                                <div key={shift.foreman_name} className="bg-surface p-5 rounded-2xl border-l-4 border-success flex justify-between items-center">
                                    <span className="text-2xl font-bold text-ink uppercase">{shift.foreman_name}</span>
                                    <span className="bg-success/20 text-success px-4 py-2 rounded-lg font-black tracking-wider">ПРАЦЮЄ</span>
                                </div>
                            )) : (
                                <div className="text-ink-subtle text-xl font-bold">Всі зміни закриті</div>
                            )}
                        </div>
                    </div>

                    {/* Information panel (time left in the shift) */}
                    <div className="bg-gradient-to-br from-accent-hover to-accent rounded-3xl p-8 shadow-2xl shadow-accent/20 flex flex-col justify-center items-center text-center">
                        <span className="text-on-accent font-black text-2xl uppercase tracking-widest mb-2">Кінець зміни через</span>
                        <div className="text-7xl font-black text-on-accent">
                            <ShiftCountdown />
                        </div>
                    </div>

                </div>
            </div>
        </div>
    );
}