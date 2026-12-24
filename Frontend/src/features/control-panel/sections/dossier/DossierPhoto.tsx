import { AvatarPicker, type AvatarPickerProps } from '@/components/ui';
import { workerPhotoUrl } from '@/api/workerPhotos.api';

interface DossierPhotoProps {
    /** Whose card this is — the id the photograph hangs on. */
    workerId: number;
    name: string;
    /** Which photograph is current, or null when there is none. */
    version: number | null;
    /** An upload or a deletion is in flight. */
    isBusy: boolean;
    onPick: (file: File) => void;
    onRemove: () => void;
    /** Re-framing, straight from the hook. Undefined when there is no photo. */
    crop?: AvatarPickerProps['crop'];
    awaitingCropCheck?: boolean;
    onAcceptCrop?: () => void;
}

/**
 * The face at the top of a dossier.
 *
 * Presentational, like every other section in this folder: the upload, the
 * deletion and the question that guards it live in `usePersonPhoto`, so the
 * card in «Люди» and the photo-only card cannot grow two opinions about them.
 *
 * The caller decides whether to draw it at all. `register_workers` is the
 * right the routes behind these buttons are gated on, and a control that is
 * absent before the click beats a 403 after it.
 */
export default function DossierPhoto({
    workerId,
    name,
    version,
    isBusy,
    onPick,
    onRemove,
    crop,
    awaitingCropCheck = false,
    onAcceptCrop,
}: DossierPhotoProps) {
    return (
        <div className="rounded-lg border border-surface-hover bg-canvas p-4">
            <AvatarPicker
                name={name}
                src={workerPhotoUrl(workerId, 'full', version)}
                // The dossier is a card, not a form: nothing here is a button
                // row wrapping the face, so tapping it can open the picture.
                // «Открывать фото любого работника побольше» — the owner,
                // 28.08.2026, about every screen that draws an avatar.
                fullSrc={workerPhotoUrl(workerId, 'full', version)}
                size="lg"
                isBusy={isBusy}
                onPick={onPick}
                {...(version !== null ? { onRemove } : {})}
                crop={crop}
                awaitingCropCheck={awaitingCropCheck}
                onAcceptCrop={onAcceptCrop}
                hint="Фон і кадр система підбирає сама. Обличчя видно скрізь, де є ім’я"
            />
        </div>
    );
}
