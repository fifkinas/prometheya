import React, { useRef } from 'react';
import { Camera, Trash2 } from 'lucide-react';

import { Avatar, type AvatarSize } from './Avatar';
import { Button } from './Button';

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
    size = 'lg',
    isBusy = false,
    disabled = false,
    onPick,
    onRemove,
    hint,
}) => {
    const inputRef = useRef<HTMLInputElement>(null);

    return (
        <div className="flex items-center gap-4">
            <Avatar name={name} src={src} size={size} />

            <div className="flex min-w-0 flex-col gap-2">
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

                {hint && <p className="m-0 text-xs text-ink-subtle">{hint}</p>}
            </div>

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
