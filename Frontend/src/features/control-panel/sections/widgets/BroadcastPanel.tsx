import { useState } from 'react';
import { MessageSquare, Send, Volume2 } from 'lucide-react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { directorApi } from '@/api/director.api';
import { audioKeys } from '@/api/queryKeys';
import { Button, Card, CardHeader, useConfirm, useToast } from '@/components/ui';

/**
 * One announcement, said now: to every phone over Telegram, or out loud.
 *
 * It sat on «Огляд» and was called «Розсилка цеху» until 28.08.2026, when the
 * owner moved it to «Звук». That put it directly above «Розклад оголошень»,
 * and two cards about announcements need to say which is which in their
 * titles: this one happens the moment the button is pressed and is never
 * heard again, the one below happens at 10:20 every day. Hence «Разове».
 *
 * The icons split the same way. The schedule keeps the megaphone; here the
 * header is a dispatch and each button names its own channel — a message to
 * the phones, or the speakers over the shop floor.
 */
export default function BroadcastPanel() {
    const toast = useToast();
    const confirm = useConfirm();
    const queryClient = useQueryClient();
    const [broadcastText, setBroadcastText] = useState('');

    const broadcastMutation = useMutation({
        mutationFn: (target: 'telegram' | 'audio') => directorApi.broadcast(broadcastText, target),
        onSuccess: (res) => {
            // The server's own words, because they name the channel: the same
            // button press either reaches phones or comes out of a speaker.
            toast.success(res.message || 'Повідомлення надіслано');
            setBroadcastText('');
        },
        onError: (error: Error) =>
            toast.error(error.message || 'Збій мережі - повідомлення не надіслано', 6000),
        // Said or failed, it left a row in «Журнал відтворень» below («ОГ-1»).
        onSettled: () => queryClient.invalidateQueries({ queryKey: audioKeys.plays() }),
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
                        <Send size={16} aria-hidden="true" />
                        Разове оголошення
                    </span>
                }
                subtitle="Сказати цеху щось просто зараз - один раз, без розкладу"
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
                        <MessageSquare size={16} aria-hidden="true" />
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
