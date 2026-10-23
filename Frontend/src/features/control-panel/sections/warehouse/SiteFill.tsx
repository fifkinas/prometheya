import { Button, Input } from '@/components/ui';

import type { SiteFillState } from './useSiteFill';

interface SiteFillProps {
    fill: SiteFillState;
}

/**
 * The top of «Новий матеріал» on «Склад» («Ж-4d»): a link to the product and
 * the button that reads it.
 *
 * What the page gave is laid out in the order the form uses it: where it came
 * from, the description to copy from, then the photo with the box that decides
 * whether it is kept. The name goes straight into the form's own field below,
 * so it is not repeated here. The description has no field to go to — a
 * material has no description column — so it is shown for reference and says
 * so, rather than being an editable box whose text is never saved.
 */
export function SiteFill({ fill }: SiteFillProps) {
    const { info } = fill;

    return (
        <div className="flex flex-col gap-3 border-b border-line pb-4">
            <Input
                label="Посилання на товар"
                type="url"
                inputMode="url"
                placeholder="https://"
                autoFocus
                value={fill.url}
                onChange={(e) => fill.setUrl(e.target.value)}
                onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                        e.preventDefault();
                        fill.read();
                    }
                }}
                hint="Назва й фото підтягнуться зі сторінки магазину. Ціна — ні."
            />
            <Button
                variant="secondary"
                size="md"
                onClick={fill.read}
                disabled={!fill.url.trim()}
                isLoading={fill.isReading}
            >
                {fill.isReading ? 'Читаю сторінку…' : 'Заповнити з сайту'}
            </Button>
            {fill.error && (
                <p role="alert" className="m-0 text-sm text-danger">
                    {fill.error}
                </p>
            )}

            {info && (
                <div className="flex flex-col gap-3 rounded-md border border-line bg-surface-raised p-3">
                    <p className="m-0 text-xs text-ink-muted">
                        {info.title
                            ? `Назву взято зі сторінки ${info.source} — її можна виправити нижче.`
                            : `На сторінці ${info.source} немає назви — впишіть її нижче.`}
                    </p>

                    {info.description && (
                        <div className="flex flex-col gap-1">
                            <span className="overline">Опис із сайту</span>
                            <p className="m-0 whitespace-pre-line text-sm text-ink">
                                {info.description}
                            </p>
                            <span className="text-xs text-ink-muted">
                                Для довідки: опис у матеріалі не зберігається.
                            </span>
                        </div>
                    )}

                    {info.image_preview ? (
                        <div className="flex items-center gap-3">
                            <img
                                src={info.image_preview}
                                alt={`Фото товару зі сторінки ${info.source}`}
                                width={80}
                                height={80}
                                className="h-20 w-20 shrink-0 rounded-md border border-line object-contain bg-surface"
                            />
                            <label className="flex items-center gap-2 text-sm text-ink">
                                <input
                                    type="checkbox"
                                    className="accent-accent"
                                    checked={fill.keepPhoto}
                                    onChange={(e) => fill.setKeepPhoto(e.target.checked)}
                                />
                                Зберегти фото з сайту
                            </label>
                        </div>
                    ) : (
                        <p className="m-0 text-sm text-ink-muted">
                            {info.image_note ||
                                'На сторінці немає фото. Його можна додати в картці матеріалу.'}
                        </p>
                    )}
                </div>
            )}
        </div>
    );
}
