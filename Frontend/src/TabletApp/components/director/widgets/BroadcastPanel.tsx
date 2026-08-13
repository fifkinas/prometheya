import { useState } from 'react';
import { Megaphone, Volume2 } from 'lucide-react';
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
        <div className="bg-surface border border-surface-raised rounded-lg p-8 shadow-lg">
            <h2 className="flex items-center gap-2 text-sm font-semibold text-ink-muted m-0 mb-5">
                <Megaphone size={16} aria-hidden="true" />
                Гучномовець цеху / Telegram-розсилка
            </h2>
            <div className="flex flex-col lg:flex-row gap-5 items-stretch lg:items-center">
                <textarea
                    className="flex-1 h-[60px] px-5 py-4 rounded-lg bg-surface-raised/50 text-ink border border-line-strong text-base font-medium resize-none outline-none focus:border-accent transition-colors shadow-inner"
                    placeholder="Введіть текст оголошення..."
                    value={broadcastText}
                    onChange={(e) => setBroadcastText(e.target.value)}
                    disabled={isBroadcasting}
                />
                <div className="flex gap-3 shrink-0">
                    <button
                        className="flex-1 lg:flex-none inline-flex items-center justify-center gap-2 bg-info hover:opacity-90 text-white px-6 py-4 rounded-lg font-semibold text-sm transition-colors disabled:opacity-50 shadow-md"
                        onClick={() => handleBroadcast('telegram')}
                        disabled={isBroadcasting}
                    >
                        <Megaphone size={16} aria-hidden="true" />
                        Telegram
                    </button>
                    <button
                        className="flex-1 lg:flex-none inline-flex items-center justify-center gap-2 bg-accent hover:opacity-90 text-on-accent px-6 py-4 rounded-lg font-semibold text-sm transition-colors disabled:opacity-50 shadow-md"
                        onClick={() => handleBroadcast('audio')}
                        disabled={isBroadcasting}
                    >
                        <Volume2 size={16} aria-hidden="true" />
                        Колонки
                    </button>
                </div>
            </div>
        </div>
    );
}
