import { createPortal } from 'react-dom';

interface WarehouseTxModalProps {
    isOpen: boolean;
    material: any;
    txType: 'IN' | 'OUT';
    amount: string;
    setAmount: (val: string) => void;
    comment: string;
    setComment: (val: string) => void;
    targetForemanId: string;
    setTargetForemanId: (val: string) => void;
    foremenList: any[];
    isSubmitting: boolean;
    onClose: () => void;
    onSubmit: () => void;
}

export default function WarehouseTxModal({
                                             isOpen, material, txType, amount, setAmount, comment, setComment,
                                             targetForemanId, setTargetForemanId, foremenList, isSubmitting, onClose, onSubmit
                                         }: WarehouseTxModalProps) {
    if (!isOpen || !material) return null;

    return createPortal(
        <div className="fixed inset-0 bg-black/80 backdrop-blur-md z-[999999] flex justify-center items-center p-5" onClick={onClose}>
            <div className={`bg-[#121214] border-2 rounded-3xl p-8 w-full max-w-[420px] shadow-2xl animate-fade-in-up ${txType === 'IN' ? 'border-[#10b981]' : 'border-[#ef4444]'}`} onClick={e => e.stopPropagation()}>
                <h2 className={`text-xl font-black uppercase m-0 mb-1 ${txType === 'IN' ? 'text-[#10b981]' : 'text-[#ef4444]'}`}>
                    {txType === 'IN' ? '📥 Оприбуткування' : '📤 Видача зі складу'}
                </h2>
                <p className="text-[#a1a1aa] font-bold text-lg mb-6">{material.name}</p>

                <div className="flex flex-col mb-4">
                    <span className="text-[11px] text-[#a1a1aa] font-black uppercase tracking-widest mb-1.5">Кількість:</span>
                    <input
                        type="number"
                        value={amount}
                        onChange={(e) => setAmount(e.target.value)}
                        placeholder="Наприклад: 100"
                        className="w-full p-4 bg-[#000] text-white border border-[#3f3f46] rounded-xl text-2xl font-black text-center outline-none focus:border-[#eab308] transition-colors"
                        autoFocus
                    />
                </div>

                {txType === 'OUT' && (
                    <div className="flex flex-col mb-4">
                        <span className="text-[11px] text-[#a1a1aa] font-black uppercase tracking-widest mb-1.5">Кому видаємо? (Telegram запит):</span>
                        <select
                            value={targetForemanId}
                            onChange={(e) => setTargetForemanId(e.target.value)}
                            className="w-full p-3.5 bg-[#000] text-white border border-[#3f3f46] rounded-xl text-sm font-bold outline-none focus:border-[#eab308] transition-colors cursor-pointer"
                        >
                            <option value="">Не обрано (Без підтвердження)</option>
                            {foremenList?.map((f: any) => (
                                <option key={f.id} value={f.id}>{f.full_name}</option>
                            ))}
                        </select>
                    </div>
                )}

                <div className="flex flex-col mb-8">
                    <span className="text-[11px] text-[#a1a1aa] font-black uppercase tracking-widest mb-1.5">Коментар (необов'язково):</span>
                    <input
                        type="text"
                        value={comment}
                        onChange={(e) => setComment(e.target.value)}
                        placeholder="Хто привіз / Кому видано..."
                        className="w-full p-3.5 bg-[#000] text-white border border-[#3f3f46] rounded-xl text-sm font-bold outline-none focus:border-[#eab308] transition-colors"
                    />
                </div>

                <div className="flex gap-3">
                    <button onClick={onClose} className="flex-1 bg-transparent border-2 border-[#3f3f46] text-[#a1a1aa] hover:border-[#71717a] hover:text-white rounded-xl py-3.5 font-black uppercase tracking-wider transition-colors cursor-pointer">
                        Скасувати
                    </button>
                    <button onClick={onSubmit} disabled={!amount || isSubmitting} className={`flex-1 rounded-xl py-3.5 font-black uppercase tracking-wider transition-all active:scale-95 cursor-pointer disabled:opacity-50 disabled:active:scale-100 ${txType === 'IN' ? 'bg-[#10b981] hover:bg-[#059669] text-black border-none' : 'bg-[#ef4444] hover:bg-[#dc2626] text-white border-none'}`}>
                        {isSubmitting ? '⏳...' : 'Підтвердити'}
                    </button>
                </div>
            </div>
        </div>,
        document.body
    );
}