import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { directorApi } from '@/api/director.api';
import { useConfirm, useToast } from '@/components/ui';

/** Shop-wide announcements: Telegram broadcast or the floor speakers. */
export default function BroadcastPanel() {
    const toast = useToast();
    const confirm = useConfirm();
    const [broadcastText, setBroadcastText] = useState('');

    const broadcastMutation = useMutation({
        mutationFn: (target: 'telegram' | 'audio') => directorApi.broadcast(broadcastText, target),
        onSuccess: () => {
            toast.success('Повідомлення надіслано');
            setBroadcastText('');
        },
        onError: (error: Error) =>
            toast.error(error.message || 'Збій мережі — повідомлення не надіслано', 6000),
    });
    const isBroadcasting = broadcastMutation.isPending;

    const handleBroadcast = async (target: 'telegram' | 'audio') => {
        if (!broadcastText.trim()) {
            toast.warning('Текст не може бути порожнім');
            return;
        }
        // The broadcast goes to EVERY phone in the shop -- confirmation is mandatory here.
        const ok = await confirm({
            title: 'Надіслати повідомлення всьому цеху?',
            message: broadcastText,
            confirmLabel: 'Надіслати',
        });
        if (!ok) return;
        broadcastMutation.mutate(target);
    };

    return (
        <div className="bg-surface border border-surface-raised rounded-[32px] p-8 shadow-lg">
            <h2 className="text-[14px] font-black text-ink-muted uppercase tracking-widest m-0 mb-5">
                📢 Гучномовець цеху / Telegram-розсилка
            </h2>
            <div className="flex flex-col lg:flex-row gap-5 items-stretch lg:items-center">
                <textarea
                    className="flex-1 h-[60px] px-5 py-4 rounded-2xl bg-surface-raised/50 text-ink border border-line-strong text-[16px] font-medium resize-none outline-none focus:border-accent transition-colors shadow-inner"
                    placeholder="Введіть текст оголошення..."
                    value={broadcastText}
                    onChange={(e) => setBroadcastText(e.target.value)}
                    disabled={isBroadcasting}
                />
                <div className="flex gap-3 shrink-0">
                    <button
                        className="flex-1 lg:flex-none bg-info hover:opacity-90 text-white px-6 py-4 rounded-2xl font-black text-[14px] uppercase tracking-widest transition-colors disabled:opacity-50 shadow-md"
                        onClick={() => handleBroadcast('telegram')}
                        disabled={isBroadcasting}
                    >
                        📨 Telegram
                    </button>
                    <button
                        className="flex-1 lg:flex-none bg-accent hover:opacity-90 text-on-accent px-6 py-4 rounded-2xl font-black text-[14px] uppercase tracking-widest transition-colors disabled:opacity-50 shadow-md"
                        onClick={() => handleBroadcast('audio')}
                        disabled={isBroadcasting}
                    >
                        🔊 Колонки
                    </button>
                </div>
            </div>
        </div>
    );
}
