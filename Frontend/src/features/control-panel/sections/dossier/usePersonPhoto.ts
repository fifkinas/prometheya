import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import { adminApi, type PhotoCrop } from '@/api/admin.api';
import { foremanKeys, staffKeys } from '@/api/queryKeys';
import { workerPhotoSourceUrl } from '@/api/workerPhotos.api';
import { useConfirm, useToast } from '@/components/ui';

interface PersonPhotoParams {
    /** Whose photograph, and the name the question before a removal says. */
    workerId: number;
    name: string;
    /** Which photograph is current when the card opens, null when none is. */
    version: number | null;
    /** The server took the change: the card clears its error and reads again. */
    onChanged: () => void;
    /** The server's own refusal, for the card to print. */
    onError: (message: string) => void;
}

/**
 * The photograph of one person: the upload, the crop, the removal and the
 * question that guards it, ready to spread into `DossierPhoto`.
 *
 * One hook for the two cards that draw it: the dossier (`useWorkerDossier`)
 * and the photo-only card («Ж-16b»), so they cannot grow two opinions.
 */
export function usePersonPhoto({
    workerId,
    name,
    version: initialVersion,
    onChanged,
    onError,
}: PersonPhotoParams) {
    const queryClient = useQueryClient();
    const confirm = useConfirm();
    const toast = useToast();

    // Held here rather than read back off the roster: the reload decides when
    // the roster comes round again, and a face that appears two minutes after
    // it was uploaded reads as an upload that did not work.
    const [version, setVersion] = useState<number | null>(initialVersion);
    /**
     * The window the current photograph was cut at, once this session knows it.
     *
     * Undefined for a photograph that was already on the card when it opened:
     * the roster carries the version and nothing else about the picture, and
     * the editor asks the source-frame route for the window it does not have.
     * Set here only so an upload and the crop that follows it do not need a
     * round trip in between.
     */
    const [crop, setCrop] = useState<PhotoCrop | undefined>(undefined);
    /** Set by an upload, cleared by «Так» - see AvatarPicker's `crop` prop. */
    const [cropUnchecked, setCropUnchecked] = useState(false);

    const refetchLists = () => {
        void queryClient.invalidateQueries({ queryKey: foremanKeys.workers() });
        // «Ж-16b»: the rows marked «лише фото» carry the version as well.
        void queryClient.invalidateQueries({ queryKey: staffKeys.photoOnly() });
    };
    const changed = () => {
        refetchLists();
        onChanged();
    };
    const refused = (e: Error) => onError(e.message || "Помилка з'єднання з сервером");

    /**
     * The photograph is stored the moment it is chosen, not by «Зберегти».
     *
     * It has nothing to do with the payroll number or the rates beside it, and
     * a half-filled form must not hold a face hostage - nor should closing the
     * dossier without saving quietly throw one away.
     */
    const upload = useMutation({
        mutationFn: (file: File) => adminApi.uploadWorkerPhoto(workerId, file),
        onSuccess: (result) => {
            setVersion(result.version);
            setCrop(result.crop);
            setCropUnchecked(true);
            changed();
            toast.success(
                result.bg_removed ? 'Фото оновлено' : 'Фото збережено, але фон прибрати не вдалося',
            );
        },
        onError: refused,
    });

    const remove = useMutation({
        mutationFn: () => adminApi.deleteWorkerPhoto(workerId),
        onSuccess: () => {
            setVersion(null);
            setCrop(undefined);
            setCropUnchecked(false);
            changed();
            toast.success('Фото видалено');
        },
        onError: refused,
    });

    const askToRemove = async () => {
        const ok = await confirm({
            title: 'Видалити фото?',
            message: `Замість обличчя ${name} скрізь будуть ініціали. Можна завантажити нове будь-коли.`,
            confirmLabel: 'Так, видалити',
            danger: true,
        });
        if (ok) remove.mutate();
    };

    const recrop = useMutation({
        mutationFn: ({ box, on }: { box: PhotoCrop; on: number }) =>
            adminApi.recropWorkerPhoto(workerId, box, on),
        onSuccess: (result) => {
            setVersion(result.version);
            setCrop(result.crop);
            // The question has been answered by doing something about it.
            setCropUnchecked(false);
            changed();
            toast.success('Кадр збережено');
        },
        // The editor stays open and prints the refusal itself. The lists read
        // the photograph again: another one may be on the card by now («Ж-16d»).
        onError: refetchLists,
    });

    return {
        name,
        version,
        isBusy: upload.isPending || remove.isPending,
        onPick: (file: File) => upload.mutate(file),
        onRemove: () => void askToRemove(),
        awaitingCropCheck: cropUnchecked,
        onAcceptCrop: () => setCropUnchecked(false),
        crop:
            version === null
                ? undefined
                : {
                      sourceUrl: workerPhotoSourceUrl(workerId, version),
                      current: crop,
                      onSave: (box: PhotoCrop) => recrop.mutateAsync({ box, on: version }),
                  },
    };
}
