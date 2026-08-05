import { useNavigate } from 'react-router-dom';
import { shortenName } from '../director.utils';

export default function LiveShiftsPanel({ visibleLiveShifts }: { visibleLiveShifts: any[] }) {
    const navigate = useNavigate();

    return (
        <div className="bg-[#1c1c1e] border border-[#2c2c2e] rounded-[32px] p-8 shadow-lg flex flex-col max-h-[450px]">
            <h2 className="text-lg font-black text-white uppercase tracking-widest mb-6 pb-4 border-b border-[#2c2c2e]">📋 Статуси Бригадирів</h2>
            <div className="flex flex-col gap-3 overflow-y-auto pr-2 scrollbar-hide">
                {visibleLiveShifts.map((shift: any) => (
                    <div key={shift.foreman_id} className="flex justify-between items-center bg-[#2c2c2e]/40 p-4 rounded-[20px] border border-[#3a3a3c]">
                        <div className="flex flex-col min-w-0 pr-3">
                            <div className="text-[16px] font-black text-white truncate">{shortenName(shift.foreman_name)}</div>
                            <div className="text-[12px] font-bold text-[#8e8e93] mt-1 tracking-wide">{shift.submitted_at !== '-' ? `Оновлено: ${shift.submitted_at}` : 'Оновлень немає'}</div>
                        </div>
                        <div className="flex items-center gap-3 shrink-0">
                            {shift.status === 'closed' || shift.status === 'exported' ? <span className="px-3 py-1.5 text-[11px] font-black uppercase tracking-wider rounded-lg border border-[#10b981]/50 bg-[#10b981]/10 text-[#10b981]">✅ ЗБЕРЕЖЕНО</span> : shift.status === 'draft' ? <span className="px-3 py-1.5 text-[11px] font-black uppercase tracking-wider rounded-lg border border-[#eab308]/50 bg-[#eab308]/10 text-[#eab308]">✍️ ВІДКРИТО</span> : <span className="px-3 py-1.5 text-[11px] font-black uppercase tracking-wider rounded-lg border border-[#3f3f46] bg-[#27272a] text-[#a1a1aa]">🔴 НЕ ПОЧИНАВ</span>}
                            {shift.shift_id && shift.status !== 'not_started' && <button className="w-10 h-10 flex items-center justify-center bg-[#3a3a3c] hover:bg-[#48484a] text-[#0a84ff] border-none rounded-full cursor-pointer transition-colors" onClick={() => navigate(`/read-only-shift/${shift.shift_id}`)}><svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"></path><circle cx="12" cy="12" r="3"></circle></svg></button>}
                        </div>
                    </div>
                ))}
            </div>
        </div>
    );
}