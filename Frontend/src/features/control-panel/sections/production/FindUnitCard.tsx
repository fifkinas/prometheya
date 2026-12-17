import { lazy, Suspense, useState, type SyntheticEvent } from 'react';
import { Camera, Search } from 'lucide-react';

import { Button, Card, CardHeader } from '@/components/ui';
import { ChunkUnavailable } from '@/features/instructions/ChunkUnavailable';
import { readSerial } from '@/features/workplace/scannedCode';
import { shortSerial } from '@/lib/serial';

import TestUnitDelete from './TestUnitDelete';
import UnitTimeline from './UnitTimeline';

// The camera is the cabinet's («П-10»): a chunk of its own, loaded on the tap.
const QrScanner = lazy(() =>
    import('@/features/workplace/QrScanner').catch(() => ({ default: ChunkUnavailable })),
);

const canScan = () =>
    typeof navigator !== 'undefined' && typeof navigator.mediaDevices?.getUserMedia === 'function';

/**
 * «Знайти виріб» — a pack's whole history by its serial («О-8», built with «П-2»).
 *
 * At a desk a wedge scanner types the ten digits into the field and presses
 * Enter itself, and a person types the short number off the label, «2808»
 * («З-12»); on a phone «Сканувати етикетку» reads the label with the
 * camera. Either way the text goes through `readSerial`, and the page never
 * follows what a QR says.
 *
 * `canCorrect` (correct_production, «КЯ-4») draws the corrections on the pack
 * found: «Позначити брак», «На переробку», «Списати» and, on each work scan,
 * «Зарахувати іншому».
 * The programmer alone also sees «Видалити назавжди (тестовий виріб)» under a
 * found pack («КЯ-8»); the server holds the same door.
 */
export default function FindUnitCard({
    canCorrect = false,
    isProgrammer = false,
}: {
    canCorrect?: boolean;
    isProgrammer?: boolean;
}) {
    const [text, setText] = useState('');
    const [serial, setSerial] = useState<string | null>(null);
    const [refusal, setRefusal] = useState<string | null>(null);
    const [scanning, setScanning] = useState(false);

    const look = (raw: string) => {
        const read = readSerial(raw);
        if ('refusal' in read) {
            setRefusal(read.refusal);
            return;
        }
        setRefusal(null);
        // «З-12»: the field keeps the number as a person reads it, «2808».
        setText(/[1-9]/.test(read.serial) ? shortSerial(read.serial) : read.serial);
        setSerial(read.serial);
    };

    const submit = (event: SyntheticEvent) => {
        event.preventDefault();
        look(text);
    };

    return (
        <Card padding="lg" className="min-w-0">
            <CardHeader
                title={
                    <span className="flex items-center gap-2">
                        <Search size={16} aria-hidden="true" />
                        Знайти виріб
                    </span>
                }
                subtitle="Хто зібрав, зварив, спаяв і перевірив пакет - за номером з етикетки."
            />
            <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
                <label className="flex min-w-0 flex-1 flex-col gap-1 text-sm text-ink">
                    Серійний номер
                    <input
                        value={text}
                        onChange={(e) => setText(e.target.value)}
                        inputMode="numeric"
                        autoComplete="off"
                        spellCheck={false}
                        enterKeyHint="search"
                        placeholder="2808"
                        className="tnum rounded-lg border border-line-strong bg-surface-raised/50 px-3 py-2 font-mono text-base text-ink outline-none focus:border-accent"
                    />
                </label>
                <Button type="submit">Знайти</Button>
                {canScan() && !scanning && (
                    <Button
                        type="button"
                        variant="secondary"
                        onClick={() => {
                            setRefusal(null);
                            setScanning(true);
                        }}
                    >
                        <Camera size={16} aria-hidden="true" />
                        Сканувати етикетку
                    </Button>
                )}
            </form>

            {scanning && (
                <div className="mt-4">
                    <Suspense fallback={<p className="text-sm text-ink-muted">Вмикаємо камеру…</p>}>
                        <QrScanner
                            onText={(scanned) => {
                                setScanning(false);
                                look(scanned);
                            }}
                            onClose={() => setScanning(false)}
                        />
                    </Suspense>
                </div>
            )}

            {refusal && (
                <p role="alert" className="mt-3 text-sm text-danger">
                    {refusal}
                </p>
            )}
            {serial && !refusal && (
                <div className="mt-4">
                    <UnitTimeline serial={serial} canCorrect={canCorrect} />
                    {isProgrammer && <TestUnitDelete serial={serial} />}
                </div>
            )}
        </Card>
    );
}
