import type { DirectorAnalytics } from '@/api/director.api';

export default function StatsRow({ analytics }: { analytics: DirectorAnalytics | null }) {
    return (
        <section className="grid grid-cols-1 md:grid-cols-3 gap-5">
            <div className="bg-surface border border-surface-raised rounded-3xl p-6 flex justify-between items-center shadow-lg">
                <span className="text-ink-muted text-[13px] font-black uppercase tracking-widest">
                    Друк сьогодні
                </span>
                <h2 className="text-4xl font-black m-0 text-ink">
                    {analytics?.global_trends?.today || 0}
                    <span className="text-sm text-ink-subtle ml-1">шт.</span>
                </h2>
            </div>
            <div className="bg-surface border border-surface-raised rounded-3xl p-6 flex justify-between items-center shadow-lg">
                <span className="text-ink-muted text-[13px] font-black uppercase tracking-widest">
                    Останні 3 дні
                </span>
                <h2 className="text-4xl font-black m-0 text-ink">
                    {analytics?.global_trends?.last_3_days || 0}
                    <span className="text-sm text-ink-subtle ml-1">шт.</span>
                </h2>
            </div>
            <div className="bg-surface border border-surface-raised rounded-3xl p-6 flex justify-between items-center shadow-lg">
                <span className="text-ink-muted text-[13px] font-black uppercase tracking-widest">
                    За тиждень
                </span>
                <h2 className="text-4xl font-black m-0 text-ink">
                    {analytics?.global_trends?.last_7_days || 0}
                    <span className="text-sm text-ink-subtle ml-1">шт.</span>
                </h2>
            </div>
        </section>
    );
}
