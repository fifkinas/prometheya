import { createPortal } from 'react-dom';

interface WarehouseMaterialModalProps {
    isOpen: boolean;
    isCreate: boolean;
    editName: string;
    setEditName: (val: string) => void;
    editUnit: string;
    setEditUnit: (val: string) => void;
    isSubmitting: boolean;
    onClose: () => void;
    onSubmit: () => void;
}

export default function WarehouseMaterialModal({
                                                   isOpen, isCreate, editName, setEditName, editUnit, setEditUnit, isSubmitting, onClose, onSubmit
                                               }: WarehouseMaterialModalProps) {
    if (!isOpen) return null;

    return createPortal(
        <div className="fixed inset-0 bg-black/80 backdrop-blur-md z-[999999] flex justify-center items-center p-4" onClick={onClose}>
            <div className="bg-[#1c1c1e] w-full max-w-[400px] p-6 rounded-3xl border-2 border-[#0a84ff] shadow-2xl animate-fade-in-up" onClick={e => e.stopPropagation()}>
                <h2 className="text-[#0a84ff] text-lg font-black uppercase m-0 mb-5">
                    {isCreate ? 'Новий матеріал' : 'Редагувати'}
                </h2>

                <div className="flex flex-col gap-4 mb-6">
                    <div>
                        <span className="text-xs text-[#a1a1aa] font-black uppercase tracking-widest mb-1.5 block">Назва (напр. Нікель 0.15):</span>
                        <input type="text" className="w-full bg-[#09090b] text-white border border-[#3f3f46] rounded-xl px-4 py-3 font-bold outline-none focus:border-[#eab308] transition-colors" value={editName} onChange={e => setEditName(e.target.value)} />
                    </div>
                    <div>
                        <span className="text-xs text-[#a1a1aa] font-black uppercase tracking-widest mb-1.5 block">Одиниці (шт, кг, м):</span>
                        <input type="text" className="w-full bg-[#09090b] text-white border border-[#3f3f46] rounded-xl px-4 py-3 font-bold outline-none focus:border-[#eab308] transition-colors" value={editUnit} onChange={e => setEditUnit(e.target.value)} />
                    </div>
                </div>

                <div className="flex gap-3">
                    <button onClick={onClose} className="flex-1 bg-transparent border-2 border-[#3f3f46] text-[#a1a1aa] hover:border-[#71717a] hover:text-white rounded-xl py-3.5 font-black uppercase tracking-wider transition-colors cursor-pointer">
                        Скасувати
                    </button>
                    <button onClick={onSubmit} disabled={isSubmitting} className="flex-[2] bg-[#0a84ff] text-white border-none py-4 rounded-xl font-black uppercase tracking-widest transition-transform active:scale-95 disabled:opacity-50 cursor-pointer">
                        {isSubmitting ? '⏳ Обробка...' : 'ЗБЕРЕГТИ'}
                    </button>
                </div>
            </div>
        </div>,
        document.body
    );
}