import type { DirectorAnalytics } from '@/api/director.api';

export default function StatsRow({ analytics }: { analytics: DirectorAnalytics | null }) {
    return (
        <section className="grid grid-cols-1 md:grid-cols-3 gap-5">
            <div className="bg-surface border border-surface-raised rounded-lg p-6 flex justify-between items-center shadow-lg">
                <span className="text-ink-muted text-sm font-semibold">
                    Р”СЂСѓРє СЃСЊРѕРіРѕРґРЅС–
                </span>
                <h2 className="text-4xl font-semibold m-0 text-ink">
                    {analytics?.global_trends?.today || 0}
                    <span className="text-sm text-ink-subtle ml-1">С€С‚.</span>
                </h2>
            </div>
            <div className="bg-surface border border-surface-raised rounded-lg p-6 flex justify-between items-center shadow-lg">
                <span className="text-ink-muted text-sm font-semibold">
                    РћСЃС‚Р°РЅРЅС– 3 РґРЅС–
                </span>
                <h2 className="text-4xl font-semibold m-0 text-ink">
                    {analytics?.global_trends?.last_3_days || 0}
                    <span className="text-sm text-ink-subtle ml-1">С€С‚.</span>
                </h2>
            </div>
            <div className="bg-surface border border-surface-raised rounded-lg p-6 flex justify-between items-center shadow-lg">
                <span className="text-ink-muted text-sm font-semibold">
                    Р—Р° С‚РёР¶РґРµРЅСЊ
                </span>
                <h2 className="text-4xl font-semibold m-0 text-ink">
                    {analytics?.global_trends?.last_7_days || 0}
                    <span className="text-sm text-ink-subtle ml-1">С€С‚.</span>
                </h2>
            </div>
        </section>
    );
}
