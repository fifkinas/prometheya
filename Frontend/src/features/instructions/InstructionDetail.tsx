import { ArrowLeft } from 'lucide-react';
import { useQuery } from '@tanstack/react-query';

import { instructionsApi } from '@/api/instructions.api';
import { instructionKeys } from '@/api/queryKeys';
import { Badge, Button, Skeleton } from '@/components/ui';

import { InstructionBody } from './InstructionBody';
import { KIND_LABELS, KIND_TONES } from './instructionLabels';
import { MediaViewer } from './MediaViewer';

interface InstructionDetailProps {
    id: number;
    /** Back to the list this instruction was opened from. */
    onBack: () => void;
    /**
     * Read at a station: links in the text are shown as words, since a tap on
     * one would open a window over the kiosk with no keyboard to close it.
     */
    station?: boolean;
}

/**
 * One instruction, read: its title, its kind, the text and every file.
 *
 * Shared by the viewer (`/instructions/:id`, the cabinet's tab) and the
 * station drawer — see `InstructionRows` for why it lives in its own module.
 * A draft reaches only a MANAGE_SYSTEM holder (the server's 404 for everyone
 * else), and says so, so a director previewing one does not mistake it for
 * what the floor sees.
 */
export function InstructionDetail({ id, onBack, station = false }: InstructionDetailProps) {
    const query = useQuery({
        queryKey: instructionKeys.one(id),
        queryFn: () => instructionsApi.get(id),
    });

    return (
        <article className="flex min-w-0 flex-col gap-4">
            <div>
                <Button variant="ghost" size="sm" onClick={onBack}>
                    <ArrowLeft size={16} aria-hidden="true" />
                    До списку інструкцій
                </Button>
            </div>

            {query.isPending ? (
                <Skeleton lines={4} />
            ) : query.isError ? (
                // The server's sentence verbatim: a deleted instruction and a
                // dead network send the reader to different next steps.
                <div className="flex flex-col items-start gap-3">
                    <p role="alert" className="text-sm font-semibold text-danger">
                        {query.error.message}
                    </p>
                    <Button variant="secondary" size="sm" onClick={() => void query.refetch()}>
                        Спробувати ще раз
                    </Button>
                </div>
            ) : (
                <>
                    <header className="flex flex-col gap-2">
                        <h2 className="text-2xl font-semibold tracking-tight text-ink">
                            {query.data.title}
                        </h2>
                        <div className="flex flex-wrap gap-2">
                            <Badge tone={KIND_TONES[query.data.kind]}>
                                {KIND_LABELS[query.data.kind]}
                            </Badge>
                            {!query.data.is_published && (
                                <Badge tone="warning">Не опубліковано</Badge>
                            )}
                        </div>
                    </header>

                    {query.data.body_md.trim() === '' && query.data.media.length === 0 ? (
                        <p className="text-sm text-ink-muted">
                            Текст цієї інструкції ще не написаний.
                        </p>
                    ) : (
                        <InstructionBody
                            markdown={query.data.body_md}
                            surface={station ? 'station' : 'page'}
                        />
                    )}

                    {query.data.media.length > 0 && (
                        <section aria-label="Вкладення" className="flex flex-col gap-5">
                            {query.data.media.map((media) => (
                                <MediaViewer key={media.id} media={media} />
                            ))}
                        </section>
                    )}
                </>
            )}
        </article>
    );
}
