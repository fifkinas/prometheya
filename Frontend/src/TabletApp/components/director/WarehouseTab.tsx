import { useState } from 'react';
import { createPortal } from 'react-dom';
import { useNavigate } from 'react-router-dom';
import { directorApi } from '@/api/director.api';

interface WarehouseTabProps {
    materials: any[];
    specs: any[];
    adminCode: string | null;
    loadData: () => void;
}

export default function WarehouseTab({ materials, adminCode, loadData }: WarehouseTabProps) {
    const navigate = useNavigate();

    // Транзакції
    const [txModalOpen, setTxModalOpen] = useState(false);
    const [selectedMaterial, setSelectedMaterial] = useState<any>(null);
    const [txType, setTxType] = useState<'IN' | 'OUT'>('IN');
    const [txAmount, setTxAmount] = useState<string>('');
    const [txComment, setTxComment] = useState<string>('');

    // Створення / Редагування
    const [editModalOpen, setEditModalOpen] = useState(false);
    const [createModalOpen, setCreateModalOpen] = useState(false);
    const [editName, setEditName] = useState('');
    const [editUnit, setEditUnit] = useState('шт');

    const [isSubmitting, setIsSubmitting] = useState(false);

    const openTxModal = (material: any, type: 'IN' | 'OUT') => {
        setSelectedMaterial(material); setTxType(type); setTxAmount('');
        setTxComment(type === 'IN' ? 'Постачання' : 'Видача в цех'); setTxModalOpen(true);
    };

    const openEditModal = (material: any) => {
        setSelectedMaterial(material); setEditName(material.name); setEditUnit(material.unit); setEditModalOpen(true);
    };

    const openCreateModal = () => {
        setEditName(''); setEditUnit('шт'); setCreateModalOpen(true);
    };

    const handleTransaction = async () => {
        if (!txAmount || parseFloat(txAmount) <= 0) return alert("Введіть коректну кількість!");
        setIsSubmitting(true);
        try {
            const finalAmount = txType === 'IN' ? parseFloat(txAmount) : -parseFloat(txAmount);
            await directorApi.addTransaction(adminCode!, selectedMaterial.id, finalAmount, txType, txComment);
            setTxModalOpen(false); loadData();
        } catch (error: any) { alert(`Помилка: ${error.response?.data?.detail || 'Відмова'}`); }
        finally { setIsSubmitting(false); }
    };

    const handleEditMaterial = async () => {
        if (!editName.trim() || !editUnit.trim()) return alert("Заповніть всі поля!");
        setIsSubmitting(true);
        try {
            await fetch(`/api/v1/director/materials/${selectedMaterial.id}`, {
                method: 'PUT', headers: { 'Content-Type': 'application/json', 'admin-code': adminCode! },
                body: JSON.stringify({ name: editName, unit: editUnit })
            });
            setEditModalOpen(false); loadData();
        } catch (error) { alert("Помилка редагування"); }
        finally { setIsSubmitting(false); }
    };

    const handleCreateMaterial = async () => {
        if (!editName.trim() || !editUnit.trim()) return alert("Заповніть всі поля!");
        setIsSubmitting(true);
        try {
            const res = await fetch(`/api/v1/director/materials`, {
                method: 'POST', headers: { 'Content-Type': 'application/json', 'admin-code': adminCode! },
                body: JSON.stringify({ name: editName, unit: editUnit })
            });
            if (!res.ok) throw new Error("Помилка");
            setCreateModalOpen(false); loadData();
        } catch (error) { alert("Помилка створення (можливо, така назва вже є)"); }
        finally { setIsSubmitting(false); }
    };

    const inputStyle = { width: '100%', padding: '12px', borderRadius: '6px', border: '1px solid #3f3f46', background: '#09090b', color: '#fff', fontSize: '1rem', outline: 'none', boxSizing: 'border-box' as const };

    return (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '25px', animation: 'fadeIn 0.3s ease' }}>

            {/* МОДАЛКА ТРАНЗАКЦІЙ */}
            {txModalOpen && selectedMaterial && createPortal(
                <div className="print-modal-overlay" onClick={() => setTxModalOpen(false)}>
                    <div className="print-modal-content" style={{ borderRadius: '12px', border: '1px solid #27272a', maxWidth: '380px', padding: '25px' }} onClick={e => e.stopPropagation()}>
                        <h2 style={{ color: txType === 'IN' ? '#10b981' : '#ef4444', margin: '0 0 5px 0', fontSize: '1.2rem', textTransform: 'uppercase' }}>{txType === 'IN' ? '↓ Прийом' : '↑ Видача'}</h2>
                        <p style={{ color: '#a1a1aa', fontSize: '0.95rem', margin: '0 0 20px 0' }}>{selectedMaterial.name}</p>

                        <div style={{ display: 'flex', flexDirection: 'column', gap: '15px', marginBottom: '20px', textAlign: 'left' }}>
                            <div>
                                <div style={{ color: '#71717a', fontSize: '0.8rem', marginBottom: '6px', textTransform: 'uppercase' }}>Кількість ({selectedMaterial.unit})</div>
                                <input type="number" value={txAmount} onChange={e => setTxAmount(e.target.value)} placeholder="0.0" style={{ ...inputStyle, fontSize: '1.5rem', fontWeight: 'bold', textAlign: 'center' }} />
                            </div>
                            <div>
                                <div style={{ color: '#71717a', fontSize: '0.8rem', marginBottom: '6px', textTransform: 'uppercase' }}>Коментар</div>
                                <input type="text" value={txComment} onChange={e => setTxComment(e.target.value)} style={inputStyle} />
                            </div>
                        </div>

                        <button onClick={handleTransaction} disabled={isSubmitting} style={{ background: txType === 'IN' ? '#10b981' : '#ef4444', color: '#000', width: '100%', padding: '14px', borderRadius: '6px', border: 'none', fontWeight: 'bold', fontSize: '1rem', cursor: isSubmitting ? 'not-allowed' : 'pointer' }}>{isSubmitting ? 'Обробка...' : 'Підтвердити'}</button>
                    </div>
                </div>, document.body
            )}

            {/* МОДАЛКА РЕДАГУВАННЯ / СТВОРЕННЯ */}
            {(editModalOpen || createModalOpen) && createPortal(
                <div className="print-modal-overlay" onClick={() => { setEditModalOpen(false); setCreateModalOpen(false); }}>
                    <div className="print-modal-content" style={{ borderRadius: '12px', border: '1px solid #3b82f6', maxWidth: '380px', padding: '25px' }} onClick={e => e.stopPropagation()}>
                        <h2 style={{ color: '#3b82f6', margin: '0 0 20px 0', fontSize: '1.2rem', textTransform: 'uppercase' }}>{createModalOpen ? 'Новий матеріал' : 'Редагувати матеріал'}</h2>
                        <div style={{ display: 'flex', flexDirection: 'column', gap: '15px', marginBottom: '20px', textAlign: 'left' }}>
                            <div>
                                <div style={{ color: '#71717a', fontSize: '0.8rem', marginBottom: '6px', textTransform: 'uppercase' }}>Назва</div>
                                <input type="text" value={editName} onChange={e => setEditName(e.target.value)} style={inputStyle} placeholder="Напр. Нікель 0.15" />
                            </div>
                            <div>
                                <div style={{ color: '#71717a', fontSize: '0.8rem', marginBottom: '6px', textTransform: 'uppercase' }}>Одиниці виміру</div>
                                <input type="text" value={editUnit} onChange={e => setEditUnit(e.target.value)} style={inputStyle} placeholder="кг / шт / м" />
                            </div>
                        </div>
                        <button onClick={createModalOpen ? handleCreateMaterial : handleEditMaterial} disabled={isSubmitting} style={{ background: '#3b82f6', color: '#fff', width: '100%', padding: '14px', borderRadius: '6px', border: 'none', fontWeight: 'bold', fontSize: '1rem', cursor: isSubmitting ? 'not-allowed' : 'pointer' }}>{isSubmitting ? 'Збереження...' : 'Зберегти'}</button>
                    </div>
                </div>, document.body
            )}

            {/* HEADER СКЛАДУ */}
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', borderBottom: '1px solid #27272a', paddingBottom: '15px', flexWrap: 'wrap', gap: '15px' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: '15px' }}>
                    <h2 style={{ fontSize: '1.2rem', fontWeight: 'bold', margin: 0, color: '#fff', textTransform: 'uppercase' }}>Управління складом</h2>
                    <span style={{ background: '#27272a', padding: '2px 8px', borderRadius: '4px', fontSize: '0.85rem', color: '#a1a1aa' }}>{materials.length} поз.</span>
                </div>
                <div style={{ display: 'flex', gap: '10px' }}>
                    <button onClick={openCreateModal} style={{ background: '#10b981', color: '#000', border: 'none', padding: '8px 16px', borderRadius: '6px', fontWeight: 'bold', cursor: 'pointer', fontSize: '0.9rem' }}>+ Додати матеріал</button>
                    <button onClick={() => navigate('/warehouse')} style={{ background: 'transparent', color: '#a1a1aa', border: '1px solid #3f3f46', padding: '8px 16px', borderRadius: '6px', fontWeight: '600', cursor: 'pointer', fontSize: '0.9rem', transition: '0.2s' }}>Перейти у WMS →</button>
                </div>
            </div>

            {/* ГРІД МАТЕРІАЛІВ */}
            {materials.length === 0 ? (
                <div style={{ padding: '60px 20px', textAlign: 'center', border: '1px dashed #27272a', borderRadius: '8px', color: '#71717a' }}>Немає заведених матеріалів.</div>
            ) : (
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(280px, 1fr))', gap: '15px' }}>
                    {materials.map(mat => {
                        const isOut = mat.current_stock <= 0;
                        return (
                            <div key={mat.id} style={{ background: '#121212', border: `1px solid ${isOut ? 'rgba(239, 68, 68, 0.3)' : '#27272a'}`, borderRadius: '8px', padding: '20px', display: 'flex', flexDirection: 'column', justifyContent: 'space-between' }}>
                                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: '15px' }}>
                                    <h3 style={{ margin: 0, fontSize: '1rem', color: '#e4e4e7', fontWeight: '600', lineHeight: '1.4' }}>{mat.name}</h3>
                                    <button onClick={() => openEditModal(mat)} style={{ background: 'transparent', border: 'none', color: '#71717a', cursor: 'pointer', fontSize: '1rem' }}>✎</button>
                                </div>
                                <div style={{ display: 'flex', alignItems: 'baseline', gap: '6px', marginBottom: '20px' }}>
                                    <span style={{ fontSize: '2rem', fontWeight: 'bold', color: isOut ? '#ef4444' : '#fff', letterSpacing: '-1px' }}>{mat.current_stock.toFixed(1)}</span>
                                    <span style={{ color: '#71717a', fontSize: '0.9rem' }}>{mat.unit}</span>
                                </div>
                                <div style={{ display: 'flex', gap: '8px' }}>
                                    <button onClick={() => openTxModal(mat, 'IN')} style={{ flex: 1, background: '#18181b', color: '#10b981', border: '1px solid #27272a', padding: '8px', borderRadius: '6px', fontWeight: '600', cursor: 'pointer', fontSize: '0.85rem' }}>+ ПРИЙОМ</button>
                                    <button onClick={() => openTxModal(mat, 'OUT')} disabled={isOut} style={{ flex: 1, background: '#18181b', color: isOut ? '#3f3f46' : '#ef4444', border: '1px solid #27272a', padding: '8px', borderRadius: '6px', fontWeight: '600', cursor: isOut ? 'not-allowed' : 'pointer', fontSize: '0.85rem' }}>- ВИДАЧА</button>
                                </div>
                            </div>
                        );
                    })}
                </div>
            )}
        </div>
    );
}