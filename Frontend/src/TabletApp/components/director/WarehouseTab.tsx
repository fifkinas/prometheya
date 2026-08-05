import { useState } from 'react';
import { createPortal } from 'react-dom';
import { useNavigate } from 'react-router-dom';
import { directorApi } from '@/api/director.api';
import { api } from '@/api/client';

interface WarehouseTabProps {
    materials: any[];
    specs: any[];
    loadData: () => void;
}

export default function WarehouseTab({ materials, loadData }: WarehouseTabProps) {
    const navigate = useNavigate();
    const [txModalOpen, setTxModalOpen] = useState(false);
    const [selectedMaterial, setSelectedMaterial] = useState<any>(null);
    const [txType, setTxType] = useState<'IN' | 'OUT'>('IN');
    const [txAmount, setTxAmount] = useState<string>('');
    const [txComment, setTxComment] = useState<string>('');

    const [editModalOpen, setEditModalOpen] = useState(false);
    const [createModalOpen, setCreateModalOpen] = useState(false);
    const [editName, setEditName] = useState('');
    const [editUnit, setEditUnit] = useState('шт');
    const [isSubmitting, setIsSubmitting] = useState(false);

    const openTxModal = (material: any, type: 'IN' | 'OUT') => {
        setSelectedMaterial(material);
        setTxType(type);
        setTxAmount('');
        setTxComment(type === 'IN' ? 'Прихід від постачальника' : 'Ручна видача');
        setTxModalOpen(true);
    };

    const openEditModal = (material: any) => {
        setSelectedMaterial(material);
        setEditName(material.name);
        setEditUnit(material.unit);
        setEditModalOpen(true);
    };

    const openCreateModal = () => {
        setEditName('');
        setEditUnit('шт');
        setCreateModalOpen(true);
    };

    const handleTransaction = async () => {
        if (!txAmount || parseFloat(txAmount) <= 0) return alert("Вкажіть суму!");
        setIsSubmitting(true);
        try {
            const finalAmount = txType === 'IN' ? parseFloat(txAmount) : -parseFloat(txAmount);
            await directorApi.addTransaction(selectedMaterial.id, finalAmount, txType, txComment);
            setTxModalOpen(false);
            loadData();
        } catch (error: any) {
            alert(`Помилка: ${error.response?.data?.detail || 'Збій'}`);
        } finally {
            setIsSubmitting(false);
        }
    };

    const handleEditMaterial = async () => {
        if (!editName.trim() || !editUnit.trim()) return alert("Заповніть поля!");
        setIsSubmitting(true);
        try {
            await api.put(`/api/v1/director/materials/${selectedMaterial.id}`, {
                name: editName,
                unit: editUnit
            });
            setEditModalOpen(false);
            loadData();
        } catch (error) {
            alert("Помилка");
        } finally {
            setIsSubmitting(false);
        }
    };

    const handleCreateMaterial = async () => {
        if (!editName.trim() || !editUnit.trim()) return alert("Заповніть поля!");
        setIsSubmitting(true);
        try {
            await directorApi.createMaterial(editName, editUnit, 0);
            setCreateModalOpen(false);
            loadData();
        } catch (error) {
            alert("Помилка (можливо, такий матеріал вже є)");
        } finally {
            setIsSubmitting(false);
        }
    };

    return (
        <div className="flex flex-col gap-5 animate-fade-in pb-10">

            {/* МОДАЛКА ТРАНЗАКЦІЙ */}
            {txModalOpen && selectedMaterial && createPortal(
                <div className="fixed inset-0 bg-black/80 backdrop-blur-md z-[999999] flex justify-center items-center p-4" onClick={() => setTxModalOpen(false)}>
                    <div className={`bg-[#1c1c1e] w-full max-w-[400px] p-6 rounded-3xl border-2 shadow-2xl animate-fade-in-up ${txType === 'IN' ? 'border-[#10b981]' : 'border-[#ef4444]'}`} onClick={e => e.stopPropagation()}>
                        <h2 className={`text-lg font-black uppercase m-0 mb-1 ${txType === 'IN' ? 'text-[#10b981]' : 'text-[#ef4444]'}`}>
                            {txType === 'IN' ? '📥 Прийом на склад' : '📤 Видача зі складу'}
                        </h2>
                        <p className="text-[#a1a1aa] text-lg font-bold m-0 mb-5">{selectedMaterial.name}</p>

                        <div className="flex flex-col gap-4 mb-6">
                            <div>
                                <span className="text-xs text-[#a1a1aa] font-black uppercase tracking-widest mb-1.5 block">Кількість:</span>
                                <input type="number" className="w-full bg-[#09090b] text-white border border-[#3f3f46] rounded-xl p-4 text-2xl font-black text-center outline-none focus:border-[#eab308] transition-colors" value={txAmount} onChange={e => setTxAmount(e.target.value)} placeholder={`в ${selectedMaterial.unit}`} autoFocus />
                            </div>
                            <div>
                                <span className="text-xs text-[#a1a1aa] font-black uppercase tracking-widest mb-1.5 block">Коментар:</span>
                                <input type="text" className="w-full bg-[#09090b] text-white border border-[#3f3f46] rounded-xl px-4 py-3 font-bold outline-none focus:border-[#eab308] transition-colors" value={txComment} onChange={e => setTxComment(e.target.value)} />
                            </div>
                        </div>

                        <button onClick={handleTransaction} disabled={isSubmitting} className={`w-full py-4 rounded-xl font-black uppercase tracking-widest transition-transform active:scale-95 disabled:opacity-50 ${txType === 'IN' ? 'bg-[#10b981] text-black' : 'bg-[#ef4444] text-white'}`}>
                            {isSubmitting ? '⏳ Обробка...' : 'ПІДТВЕРДИТИ'}
                        </button>
                    </div>
                </div>, document.body
            )}

            {/* МОДАЛКА РЕДАГУВАННЯ / СТВОРЕННЯ */}
            {(editModalOpen || createModalOpen) && createPortal(
                <div className="fixed inset-0 bg-black/80 backdrop-blur-md z-[999999] flex justify-center items-center p-4" onClick={() => { setEditModalOpen(false); setCreateModalOpen(false); }}>
                    <div className="bg-[#1c1c1e] w-full max-w-[400px] p-6 rounded-3xl border-2 border-[#0a84ff] shadow-2xl animate-fade-in-up" onClick={e => e.stopPropagation()}>
                        <h2 className="text-[#0a84ff] text-lg font-black uppercase m-0 mb-5">
                            {createModalOpen ? 'Новий матеріал' : 'Редагувати'}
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

                        <button onClick={createModalOpen ? handleCreateMaterial : handleEditMaterial} disabled={isSubmitting} className="w-full bg-[#0a84ff] text-white py-4 rounded-xl font-black uppercase tracking-widest transition-transform active:scale-95 disabled:opacity-50">
                            {isSubmitting ? '⏳ Обробка...' : 'ЗБЕРЕГТИ'}
                        </button>
                    </div>
                </div>, document.body
            )}

            {/* ШАПКА */}
            <div className="bg-[#1c1c1e] border border-[#2c2c2e] p-5 rounded-2xl flex justify-between items-center flex-wrap gap-4 shadow-md">
                <div className="flex items-center gap-3">
                    <h2 className="text-lg font-black text-white m-0 uppercase tracking-widest">Управління складом</h2>
                    <span className="bg-[#27272a] px-2 py-1 rounded-md text-xs text-[#a1a1aa] font-black">{materials.length} поз.</span>
                </div>
                <div className="flex flex-wrap gap-3 w-full sm:w-auto">
                    <button className="flex-1 sm:flex-none bg-[#10b981] hover:bg-[#059669] text-black px-5 py-2.5 rounded-xl font-black uppercase text-xs tracking-wider transition-transform active:scale-95" onClick={openCreateModal}>+ Додати матеріал</button>
                    <button className="flex-1 sm:flex-none bg-transparent border border-[#3f3f46] hover:border-[#71717a] text-[#a1a1aa] hover:text-white px-5 py-2.5 rounded-xl font-black uppercase text-xs tracking-wider transition-colors" onClick={() => navigate('/warehouse')}>Перейти у WMS →</button>
                </div>
            </div>

            {/* СПИСОК МАТЕРІАЛІВ */}
            {materials.length === 0 ? (
                <div className="p-10 text-center border border-dashed border-[#3f3f46] rounded-2xl text-[#71717a] font-bold">Склад порожній.</div>
            ) : (
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4">
                    {materials.map(mat => {
                        const isOut = mat.current_stock <= 0;
                        return (
                            <div key={mat.id} className={`bg-[#121214] border rounded-2xl p-5 flex flex-col gap-4 transition-colors ${isOut ? 'border-red-500/30' : 'border-[#27272a]'}`}>
                                <div className="flex justify-between items-start">
                                    <h3 className="m-0 text-base text-white font-bold">{mat.name}</h3>
                                    <button onClick={() => openEditModal(mat)} className="bg-transparent border-none text-[#71717a] hover:text-white cursor-pointer transition-colors">✏️</button>
                                </div>
                                <div className="flex items-baseline gap-2">
                                    <span className={`text-4xl font-black ${isOut ? 'text-red-500' : 'text-white'}`}>{mat.current_stock.toFixed(1)}</span>
                                    <span className="text-[#71717a] font-bold">{mat.unit}</span>
                                </div>
                                <div className="flex gap-2 mt-auto">
                                    <button onClick={() => openTxModal(mat, 'IN')} className="flex-1 bg-[#1c1c1e] text-[#10b981] hover:bg-[#27272a] border border-[#2c2c2e] py-2.5 rounded-xl font-black text-xs uppercase tracking-wider transition-colors">+ Прийом</button>
                                    <button onClick={() => openTxModal(mat, 'OUT')} disabled={isOut} className={`flex-1 py-2.5 rounded-xl font-black text-xs uppercase tracking-wider transition-colors border border-[#2c2c2e] ${isOut ? 'bg-[#1c1c1e] text-[#3f3f46]' : 'bg-[#1c1c1e] text-[#ef4444] hover:bg-[#27272a]'}`}>- Видача</button>
                                </div>
                            </div>
                        );
                    })}
                </div>
            )}
        </div>
    );
}