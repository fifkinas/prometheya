import { shortenName } from '@/TabletApp/components/director/director.utils';

export default function PrintMatrixPanel({ matrix }: { matrix: any[] }) {
    return (
        <div className="bg-[#1c1c1e] border border-[#2c2c2e] rounded-[32px] p-8 shadow-lg flex flex-col max-h-[450px]">
            <h2 className="text-lg font-black text-white uppercase tracking-widest mb-6 pb-4 border-b border-[#2c2c2e]">🖨 Матриця Друку</h2>
            <div className="flex flex-col gap-4 overflow-y-auto pr-2 scrollbar-hide">
                {matrix && matrix.length > 0 ? matrix.map((item: any, idx: number) => (
                    <div key={idx} className="bg-[#2c2c2e]/40 p-5 rounded-[24px] border border-[#3a3a3c]">
                        <div className="flex justify-between items-center mb-4 pb-4 border-b border-[#3a3a3c]/50">
                            <span className="font-black text-[#0a84ff] uppercase tracking-widest text-[16px]">{shortenName(item.author)}</span>
                            <span className="text-[#eab308] font-black text-xl">{item.total_by_author} <span className="text-[13px] text-[#8e8e93]">шт.</span></span>
                        </div>
                        <div className="flex flex-col gap-2">
                            {item.printed_for.map((t: any, i: number) => (
                                <div key={i} className="flex justify-between text-[14px] font-bold text-[#a1a1aa] pl-3 border-l-2 border-[#48484a]">
                                    <span className="truncate pr-3">↳ для {shortenName(t.target)}</span>
                                    <span className="text-white font-black shrink-0">{t.amount}</span>
                                </div>
                            ))}
                        </div>
                    </div>
                )) : <div className="text-center text-[#71717a] py-8 font-black uppercase tracking-widest">Друків сьогодні не було</div>}
            </div>
        </div>
    );
}