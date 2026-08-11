import { useNavigate } from 'react-router-dom';
import { shortenName } from '../director.utils';
import type { ShiftLiveStatus } from '@/api/director.api';

export default function LiveShiftsPanel({
    visibleLiveShifts,
}: {
    visibleLiveShifts: ShiftLiveStatus[];
}) {
    const navigate = useNavigate();

    return (
        <div className="bg-surface border border-surface-raised rounded-[32px] p-8 shadow-lg flex flex-col max-h-[450px]">
            <h2 className="text-lg font-black text-ink uppercase tracking-widest mb-6 pb-4 border-b border-surface-raised">
                📋 Статуси Бригадирів
            </h2>
            <div className="flex flex-col gap-3 overflow-y-auto pr-2 scrollbar-hide">
                {visibleLiveShifts.map((shift) => (
                    <div
                        key={shift.foreman_id}
                        className="flex justify-between items-center bg-surface-raised/40 p-4 rounded-[20px] border border-line-strong"
                    >
                        <div className="flex flex-col min-w-0 pr-3">
                            <div className="text-[16px] font-black text-ink truncate">
                                {shortenName(shift.foreman_name)}
                            </div>
                            <div className="text-[12px] font-bold text-ink-muted mt-1 tracking-wide">
                                {shift.submitted_at !== '-'
                                    ? `Оновлено: ${shift.submitted_at}`
                                    : 'Оновлень немає'}
                            </div>
                        </div>
                        <div className="flex items-center gap-3 shrink-0">
                            {shift.status === 'closed' || shift.status === 'exported' ? (
                                <span className="px-3 py-1.5 text-[11px] font-black uppercase tracking-wider rounded-lg border border-success/50 bg-success/10 text-success">
                                    ✅ ЗБЕРЕЖЕНО
                                </span>
                            ) : shift.status === 'draft' ? (
                                <span className="px-3 py-1.5 text-[11px] font-black uppercase tracking-wider rounded-lg border border-accent/50 bg-accent/10 text-accent-text">
                                    ✍️ ВІДКРИТО
                                </span>
                            ) : (
                                <span className="px-3 py-1.5 text-[11px] font-black uppercase tracking-wider rounded-lg border border-line-strong bg-surface-hover text-ink-muted">
                                    🔴 НЕ ПОЧИНАВ
                                </span>
                            )}
                            {shift.shift_id && shift.status !== 'not_started' && (
                                <button
                                    className="w-10 h-10 flex items-center justify-center bg-line-strong hover:opacity-90 text-info border-none rounded-full cursor-pointer transition-colors"
                                    onClick={() => navigate(`/read-only-shift/${shift.shift_id}`)}
                                >
                                    <svg
                                        xmlns="http://www.w3.org/2000/svg"
                                        width="18"
                                        height="18"
                                        viewBox="0 0 24 24"
                                        fill="none"
                                        stroke="currentColor"
                                        strokeWidth="2.5"
                                        strokeLinecap="round"
                                        strokeLinejoin="round"
                                    >
                                        <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"></path>
                                        <circle cx="12" cy="12" r="3"></circle>
                                    </svg>
                                </button>
                            )}
                        </div>
                    </div>
                ))}
            </div>
        </div>
    );
}
