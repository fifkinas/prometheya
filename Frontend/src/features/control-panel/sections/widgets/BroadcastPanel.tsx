import { useState } from 'react';
import { Megaphone, Volume2 } from 'lucide-react';
import { useMutation } from '@tanstack/react-query';
import { directorApi } from '@/api/director.api';
import { Button, Card, CardHeader, useConfirm, useToast } from '@/components/ui';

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
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Megaphone size={16} aria-hidden="true" />
                        Розсилка цеху
                    </span>
                }
            />
            <div className="flex flex-col lg:flex-row gap-5 items-stretch lg:items-center">
                <textarea
                    aria-label="Текст оголошення"
                    className="flex-1 min-w-0 h-[60px] px-5 py-4 rounded-lg bg-surface-raised/50 text-ink border border-line text-base font-medium resize-none outline-none focus:border-accent transition-colors"
                    placeholder="Введіть текст оголошення…"
                    value={broadcastText}
                    onChange={(e) => setBroadcastText(e.target.value)}
                    disabled={isBroadcasting}
                />
                <div className="flex gap-3 shrink-0">
                    <Button
                        variant="secondary"
                        className="flex-1 lg:flex-none"
                        onClick={() => void handleBroadcast('telegram')}
                        disabled={isBroadcasting}
                    >
                        <Megaphone size={16} aria-hidden="true" />
                        Telegram
                    </Button>
                    <Button
                        variant="secondary"
                        className="flex-1 lg:flex-none"
                        onClick={() => void handleBroadcast('audio')}
                        disabled={isBroadcasting}
                    >
                        <Volume2 size={16} aria-hidden="true" />
                        Колонки
                    </Button>
                </div>
            </div>
        </Card>
    );
}
