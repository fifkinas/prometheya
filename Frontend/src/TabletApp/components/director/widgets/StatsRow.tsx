export default function StatsRow({ analytics }: { analytics: any }) {
    return (
        <section className="grid grid-cols-1 md:grid-cols-3 gap-5">
            <div className="bg-[#1c1c1e] border border-[#2c2c2e] rounded-3xl p-6 flex justify-between items-center shadow-lg">
                <span className="text-[#8e8e93] text-[13px] font-black uppercase tracking-widest">Друк сьогодні</span>
                <h2 className="text-4xl font-black m-0 text-white">{analytics?.global_trends?.today || 0}<span className="text-sm text-[#71717a] ml-1">шт.</span></h2>
            </div>
            <div className="bg-[#1c1c1e] border border-[#2c2c2e] rounded-3xl p-6 flex justify-between items-center shadow-lg">
                <span className="text-[#8e8e93] text-[13px] font-black uppercase tracking-widest">Останні 3 дні</span>
                <h2 className="text-4xl font-black m-0 text-white">{analytics?.global_trends?.last_3_days || 0}<span className="text-sm text-[#71717a] ml-1">шт.</span></h2>
            </div>
            <div className="bg-[#1c1c1e] border border-[#2c2c2e] rounded-3xl p-6 flex justify-between items-center shadow-lg">
                <span className="text-[#8e8e93] text-[13px] font-black uppercase tracking-widest">За тиждень</span>
                <h2 className="text-4xl font-black m-0 text-white">{analytics?.global_trends?.last_7_days || 0}<span className="text-sm text-[#71717a] ml-1">шт.</span></h2>
            </div>
        </section>
    );
}