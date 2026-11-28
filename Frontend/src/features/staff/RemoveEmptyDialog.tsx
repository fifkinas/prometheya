import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { directorKeys, foremanKeys, staffKeys } from '@/api/queryKeys';
import { staffApi } from '@/api/staff.api';
import { Button, LoadFailed, Modal, Skeleton, useToast } from '@/components/ui';

interface RemoveEmptyDialogProps {
    isOpen: boolean;
    workerId: number;
    onClose: () => void;
    /** After the server removed the card: the roster opens without it. */
    onRemoved: () => void;
    /** Not empty: the two ways out the sentence names. */
    onMerge: () => void;
    onArchive?: (() => void) | undefined;
}

/**
 * «Видалити порожню картку» (P-159 amendment 2, S3): the confirmation reads
 * what the card holds first (`GET /admin/workers/{id}/remove-empty-preview`).
 *
 * Empty — the server's sentence with the count of absence marks that go with
 * the card, and the button that says it is for good. Not empty — the list,
 * and the merge or the archive instead. A refusal is the server's sentence
 * here and nothing closes (invariant 29).
 */
export default function RemoveEmptyDialog({
    isOpen,
    workerId,
    onClose,
    onRemoved,
    onMerge,
    onArchive,
}: RemoveEmptyDialogProps) {
    const toast = useToast();
    const queryClient = useQueryClient();
    const [refusal, setRefusal] = useState<string | null>(null);

    const preview = useQuery({
        queryKey: staffKeys.emptyPreview(workerId),
        queryFn: () => staffApi.getEmptyPreview(workerId),
        enabled: isOpen,
        staleTime: 0,
    });
    const seen = preview.data;

    const remove = useMutation({
        mutationFn: () => staffApi.removeEmptyWorker(workerId),
        onSuccess: () => {
            toast.success(`Картку № ${seen?.number ?? String(workerId)} видалено`, 6000);
            void queryClient.invalidateQueries({ queryKey: staffKeys.roster() });
            void queryClient.invalidateQueries({ queryKey: directorKeys.all });
            void queryClient.invalidateQueries({ queryKey: foremanKeys.workers() });
            onClose();
            onRemoved();
        },
        onError: (err: Error) => {
            setRefusal(err.message);
            void preview.refetch();
        },
    });

    const close = () => {
        setRefusal(null);
        onClose();
    };

    let footer: React.ReactNode;
    if (seen?.empty && !seen.refusal) {
        footer = (
            <div className="flex flex-wrap justify-end gap-2">
                <Button variant="secondary" onClick={close}>
                    Не видаляти
                </Button>
                <Button
                    variant="danger"
                    isLoading={remove.isPending}
                    onClick={() => remove.mutate()}
                >
                    Видалити картку № {seen.number} назавжди
                </Button>
            </div>
        );
    } else if (seen && !seen.empty) {
        footer = (
            <div className="flex flex-wrap justify-end gap-2">
                {onArchive && !seen.archived && (
                    <Button
                        variant="secondary"
                        onClick={() => {
                            close();
                            onArchive();
                        }}
                    >
                        Архівувати
                    </Button>
                )}
                <Button
                    variant="primary"
                    onClick={() => {
                        close();
                        onMerge();
                    }}
                >
                    Об’єднати з іншою карткою…
                </Button>
            </div>
        );
    }

    return (
        <Modal
            isOpen={isOpen}
            onClose={close}
            title="Видалити порожню картку"
            size="md"
            footer={footer}
        >
            <div className="flex flex-col gap-3">
                {refusal && (
                    <p role="alert" className="m-0 text-sm font-semibold text-danger">
                        {refusal}
                    </p>
                )}
                {preview.isLoading && <Skeleton lines={3} />}
                {preview.isError && !seen && (
                    <LoadFailed
                        text={`Не вдалося прочитати, що є на картці: ${preview.error.message}`}
                        busy={preview.isFetching}
                        onRetry={() => void preview.refetch()}
                    />
                )}
                {seen && (
                    <>
                        <p className="m-0 text-sm text-ink">
                            <span className="font-semibold">{seen.full_name}</span>, № {seen.number}
                        </p>
                        <p className="m-0 text-sm text-ink">{seen.says}</p>
                        {seen.refusal && (
                            <p className="m-0 text-sm font-semibold text-danger">{seen.refusal}</p>
                        )}
                    </>
                )}
            </div>
        </Modal>
    );
}
