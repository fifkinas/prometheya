import React, { useRef, useState } from 'react';
import { Camera, Crop as CropIcon, Trash2 } from 'lucide-react';

import { Avatar, type AvatarSize } from './Avatar';
import { Button } from './Button';
import { PhotoCropEditor, type Crop } from './PhotoCropEditor';

/**
 * What the file dialog offers, and what `_decode` on the server accepts.
 *
 * HEIC is absent because Pillow cannot read it. An iPhone left on «High
 * Efficiency» produces one, and this list is what keeps the person out of a
 * round trip that ends in a 422 — the picker simply does not offer the file.
 */
const ACCEPT = 'image/jpeg,image/png,image/webp';

export interface AvatarPickerProps {
    /** Whose face it is. Also what the initials fall back to. */
    name: string;
    src?: string | undefined;
    /**
     * Passed straight to `Avatar`: the same face at full size, which turns the
     * thumbnail into a button that opens it. Offer it wherever the picker sits
     * on a card the person is reading rather than a form they are filling in —
     * the picture beside «Змінити фото» is 64px, and «is this the right
     * person» is not a question 64px answers.
     */
    fullSrc?: string | undefined;
    size?: AvatarSize;
    /** An upload or a deletion is in flight. */
    isBusy?: boolean;
    disabled?: boolean;
    /** A file the person chose. Validation of it belongs to the caller. */
    onPick: (file: File) => void;
    /**
     * Absent when there is nothing to take off. Deliberately NOT confirmed
     * here: in the registration form «прибрати» drops a file that was never
     * uploaded, and asking «ви впевнені?» about that is noise. The screens
     * that really delete something from the server confirm at the call site.
     */
    onRemove?: (() => void) | undefined;
    /** A line under the buttons — what the picture is for, or what went wrong. */
    hint?: string | undefined;
    /**
     * Cropping, when the card belongs to somebody who exists.
     *
     * All three arrive together or none of them do. Absent in the registration
     * form, where there is no id yet to fetch a source frame from, and absent
     * for a photograph uploaded before the source frame was kept — the button
     * is then not drawn at all, rather than drawn and refused.
     */
    crop?:
        | {
              sourceUrl: string;
              current: Crop | undefined;
              isSaving: boolean;
              onSave: (crop: Crop) => void;
          }
        | undefined;
    /**
     * Set right after an upload, cleared when the person answers.
     *
     * The server centres the face on its own reading of the silhouette, and it
     * is a reading — hair, hats and a hand raised to wave all move it. So the
     * new picture is shown back with «Кадр правильний?» rather than assumed
     * correct: one glance confirms it, and the alternative is HR discovering a
     * cropped forehead in the roster a week later with no idea it was fixable.
     */
    awaitingCropCheck?: boolean;
    onAcceptCrop?: (() => void) | undefined;
}

/**
 * A face, with the two buttons that change it.
 *
 * The `<input type="file">` is hidden and driven by a `Button`, because a bare
 * file input renders as an unstyled OS control with an English «No file
 * chosen» beside it — on a screen that is Ukrainian everywhere else.
 *
 * The input's value is cleared after every pick. Without that, choosing the
 * same file again after a failed upload fires no `change` event at all: the
 * value has not changed, so the browser stays quiet, and the person concludes
 * the button is broken.
 */
export const AvatarPicker: React.FC<AvatarPickerProps> = ({
    name,
    src,
    fullSrc,
    size = 'lg',
    isBusy = false,
    disabled = false,
    onPick,
    onRemove,
    hint,
    crop,
    awaitingCropCheck = false,
    onAcceptCrop,
}) => {
    const inputRef = useRef<HTMLInputElement>(null);
    const [editorOpen, setEditorOpen] = useState(false);

    return (
        <div className="flex items-center gap-4">
            <Avatar name={name} src={src} fullSrc={fullSrc} size={size} />

            {/* flex-1, so the buttons and the hint have the rest of the row.
                Without it the column was sized by its widest button and the
                hint — one long sentence — wrapped to four lines beside a
                mostly empty card. */}
            <div className="flex min-w-0 flex-1 flex-col gap-2">
                {awaitingCropCheck && crop ? (
                    // In place of the usual buttons, not beside them. The
                    // question has exactly two answers and the person is
                    // looking at the picture that decides which — anything
                    // else on the row is something to read past first.
                    <div className="flex flex-wrap items-center gap-2">
                        <span className="text-sm font-medium">Кадр правильний?</span>
                        <Button type="button" size="sm" onClick={onAcceptCrop}>
                            Так
                        </Button>
                        <Button
                            type="button"
                            variant="secondary"
                            size="sm"
                            onClick={() => setEditorOpen(true)}
                        >
                            <CropIcon size={16} aria-hidden="true" />
                            Змінити кадрування
                        </Button>
                    </div>
                ) : (
                    <div className="flex flex-wrap gap-2">
                        <Button
                            type="button"
                            variant="secondary"
                            size="sm"
                            isLoading={isBusy}
                            disabled={disabled}
                            onClick={() => inputRef.current?.click()}
                        >
                            <Camera size={16} aria-hidden="true" />
                            {src ? 'Змінити фото' : 'Додати фото'}
                        </Button>

                        {crop && src && (
                            <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                disabled={disabled || isBusy}
                                onClick={() => setEditorOpen(true)}
                            >
                                <CropIcon size={16} aria-hidden="true" />
                                Кадрування
                            </Button>
                        )}

                        {onRemove && (
                            <Button
                                type="button"
                                variant="ghost"
                                size="sm"
                                disabled={disabled || isBusy}
                                onClick={onRemove}
                            >
                                <Trash2 size={16} aria-hidden="true" />
                                Видалити фото
                            </Button>
                        )}
                    </div>
                )}

                {hint && <p className="m-0 text-xs text-ink-subtle">{hint}</p>}
            </div>

            {crop && (
                <PhotoCropEditor
                    isOpen={editorOpen}
                    onClose={() => setEditorOpen(false)}
                    sourceUrl={crop.sourceUrl}
                    initialCrop={crop.current}
                    name={name}
                    isSaving={crop.isSaving}
                    onSave={(box) => {
                        crop.onSave(box);
                        setEditorOpen(false);
                    }}
                />
            )}

            <input
                ref={inputRef}
                type="file"
                accept={ACCEPT}
                aria-label="Фото працівника"
                className="hidden"
                onChange={(e) => {
                    const file = e.target.files?.[0];
                    e.target.value = '';
                    if (file) onPick(file);
                }}
            />
        </div>
    );
};
