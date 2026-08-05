import { useState } from 'react';
import { api } from '@/api/client';

export default function BroadcastPanel() {
    const [broadcastText, setBroadcastText] = useState('');
    const [isBroadcasting, setIsBroadcasting] = useState(false);

    const handleBroadcast = async (target: 'telegram' | 'audio') => {
        if (!broadcastText.trim()) return alert('Текст не може бути порожнім!');
        if (!window.confirm("Увага: це почує весь цех! Відправляємо?")) return;

        setIsBroadcasting(true);
        try {
            await api.post('/api/v1/director/broadcast', { text: broadcastText, target });
            alert(`Відправлено!`);
            setBroadcastText('');
        } catch (e) {
            alert("Збій мережі");
        } finally {
            setIsBroadcasting(false);
        }
    };

    return (
        <div className="bg-[#1c1c1e] border border-[#2c2c2e] rounded-[32px] p-8 shadow-lg">
            <h2 className="text-[14px] font-black text-[#a1a1aa] uppercase tracking-widest m-0 mb-5">
                📢 Гучномовець цеху / Telegram-розсилка
            </h2>
            <div className="flex flex-col lg:flex-row gap-5 items-stretch lg:items-center">
                <textarea
                    className="flex-1 h-[60px] px-5 py-4 rounded-2xl bg-[#2c2c2e]/50 text-white border border-[#3a3a3c] text-[16px] font-medium resize-none outline-none focus:border-[#eab308] transition-colors shadow-inner"
                    placeholder="Введіть текст оголошення..."
                    value={broadcastText}
                    onChange={e => setBroadcastText(e.target.value)}
                    disabled={isBroadcasting}
                />
                <div className="flex gap-3 shrink-0">
                    <button className="flex-1 lg:flex-none bg-[#0a84ff] hover:bg-[#007aff] text-white px-6 py-4 rounded-2xl font-black text-[14px] uppercase tracking-widest transition-colors disabled:opacity-50 shadow-md" onClick={() => handleBroadcast('telegram')} disabled={isBroadcasting}>📨 Telegram</button>
                    <button className="flex-1 lg:flex-none bg-[#bf5af2] hover:bg-[#af52de] text-white px-6 py-4 rounded-2xl font-black text-[14px] uppercase tracking-widest transition-colors disabled:opacity-50 shadow-md" onClick={() => handleBroadcast('audio')} disabled={isBroadcasting}>🔊 Колонки</button>
                </div>
            </div>
        </div>
    );
}