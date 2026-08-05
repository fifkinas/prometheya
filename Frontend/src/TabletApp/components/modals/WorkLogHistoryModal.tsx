import { useState } from 'react';
import { createPortal } from 'react-dom';

interface WorkLogHistoryModalProps {
    aggLog: any;
    onClose: () => void;
    onDelete: (logId: number) => void;
    onAddDefect: (amount: string) => void;
    isPending: boolean;
}

export default function WorkLogHistoryModal({ aggLog, onClose, onDelete, onAddDefect, isPending }: WorkLogHistoryModalProps) {
    const [defectAmount, setDefectAmount] = useState('');

    if (!aggLog) return null;

    const handleAdd = () => {
        onAddDefect(defectAmount);
        setDefectAmount('');
    };

    return createPortal(
        <div className="fixed inset-0 bg-black/85 backdrop-blur-sm z-[999999] flex justify-center items-center p-5" onClick={onClose}>
            <div className="bg-[#121214] border border-[#3f3f46] p-6 rounded-2xl w-full max-w-[420px] animate-fade-in-up shadow-2xl" onClick={e => e.stopPropagation()}>
                <div className="flex justify-between items-start mb-4">
                    <div>
                        <h2 className="text-white text-xl mt-0 mb-1 uppercase font-black leading-tight">{aggLog.worker_name}</h2>
                        <div className="text-[#eab308] font-bold text-sm">{aggLog.battery_name} ({aggLog.task_type})</div>
                    </div>
                    <button className="bg-transparent border-none text-[#71717a] hover:text-white text-xl cursor-pointer transition-colors" onClick={onClose}>✕</button>
                </div>

                <div className="bg-[#09090b] rounded-xl p-3 mb-5 border border-[#27272a] max-h-[200px] overflow-y-auto scrollbar-hide">
                    <div className="text-xs text-[#a1a1aa] uppercase mb-2 font-bold tracking-widest">Історія записів:</div>
                    {aggLog.history.map((log: any) => (
                        <div key={log.id} className="flex justify-between items-center py-2.5 border-b border-[#18181b] last:border-0">
                            <div className="flex gap-2 items-center">
                                <span className={`font-black text-lg ${log.is_defect ? 'text-red-500' : 'text-[#10b981]'}`}>
                                    {log.is_defect ? '-' : '+'}{log.amount} шт.
                                </span>
                                {log.is_defect && <span className="bg-red-500/20 text-red-500 px-2 py-0.5 rounded text-[0.7rem] font-bold">БРАК</span>}
                            </div>
                            <button
                                disabled={isPending}
                                onClick={() => onDelete(log.id)}
                                className="bg-transparent border border-[#3f3f46] text-[#71717a] rounded-lg px-3 py-1.5 text-xs font-bold uppercase tracking-wider cursor-pointer hover:bg-[#27272a] hover:text-white transition-colors disabled:opacity-50"
                            >
                                Видалити
                            </button>
                        </div>
                    ))}
                </div>

                <div className="bg-red-500/10 border border-red-500/30 rounded-xl p-4">
                    <div className="text-red-500 font-bold mb-3 text-xs uppercase tracking-widest">Зафіксувати брак</div>
                    <div className="flex gap-3">
                        <input
                            type="number"
                            placeholder="Кількість..."
                            value={defectAmount}
                            onChange={e => setDefectAmount(e.target.value)}
                            className="w-full bg-[#000] text-white border border-red-500/50 rounded-lg px-4 py-3 text-lg font-black text-center outline-none focus:border-red-500 transition-colors"
                        />
                        <button
                            onClick={handleAdd}
                            disabled={isPending || !defectAmount}
                            className="bg-red-500 text-white border-none rounded-lg px-6 font-black uppercase tracking-wider cursor-pointer transition-transform active:scale-95 disabled:opacity-50 disabled:active:scale-100 hover:bg-red-600"
                        >
                            Додати
                        </button>
                    </div>
                </div>
            </div>
        </div>, document.body
    );
}