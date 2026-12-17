import { useId } from 'react';

import { DateField, Input } from '@/components/ui';
import { todayKyivISO } from '@/lib/date';

import { refusalAnchor, type OrderField } from './refusal';

/**
 * One field of «Кому і коли»: the `Input` primitive with its hint and its
 * refusal drawn here, so both read at 13 px on a phone (the primitive's own
 * hint is 12 px everywhere) and the refusal carries the anchor D10 scrolls to.
 * The label too: the primitive's overline is 11 px, under the form's floor.
 */
function Field({
    field,
    label,
    hint,
    error,
    ...props
}: {
    field: OrderField;
    label: string;
    hint: string;
    error: string | undefined;
} & Omit<React.ComponentPropsWithRef<'input'>, 'id'>) {
    const id = refusalAnchor(field);
    const noteId = `${id}-note`;
    return (
        <div className="flex min-w-0 flex-col gap-2">
            <label htmlFor={id} className="pl-2 overline text-[13px]! sm:text-xs!">
                {label}
            </label>
            <Input
                id={id}
                aria-invalid={error ? true : undefined}
                aria-describedby={noteId}
                className={error ? 'border-danger!' : ''}
                {...props}
            />
            {error ? (
                <p
                    id={noteId}
                    role="alert"
                    className="m-0 pl-2 text-[13px] font-semibold text-danger sm:text-xs"
                >
                    {error}
                </p>
            ) : (
                <p id={noteId} className="m-0 pl-2 text-[13px] text-ink-subtle sm:text-xs">
                    {hint}
                </p>
            )}
        </div>
    );
}

/**
 * «Кому і коли» («У-9a», P-167 D4): the customer, prefilled from the newest
 * order and suggesting the earlier ones (`GET /orders/customers`, a native
 * `datalist` — the browser's own list, keyboard and touch included, and a
 * free text still goes through when the customer is new), their number, and
 * the term with the queue's real rule as its hint. The term is `DateField`
 * (D14): «дд.мм.рррр» whatever the browser's language, and an unreadable text
 * is reported up through `onTermReadable` so the press places nothing.
 */
export default function OrderHeaderFields({
    customer,
    onCustomer,
    customers,
    externalNumber,
    onExternalNumber,
    due,
    onDue,
    onTermReadable,
    onLeave,
    errors,
    dueNote = null,
}: {
    customer: string;
    onCustomer: (value: string) => void;
    customers: readonly string[];
    externalNumber: string;
    onExternalNumber: (value: string) => void;
    due: string;
    onDue: (value: string) => void;
    onTermReadable: (readable: boolean) => void;
    /** Leaving the term asks the plant at once (D3). */
    onLeave: () => void;
    errors: Partial<Record<OrderField, string>>;
    /** «ЗВ-7»: why the term of a continued order opened empty. */
    dueNote?: string | null;
}) {
    const listId = useId();
    return (
        <section
            aria-labelledby={`${listId}-title`}
            className="flex flex-col gap-4 rounded-lg border border-line bg-surface p-5"
        >
            <h3 id={`${listId}-title`} className="m-0 text-base font-semibold text-ink">
                Кому і коли
            </h3>
            <Field
                field="customer"
                label="Замовник"
                hint="Від кого це замовлення - фірма або людина."
                error={errors.customer}
                value={customer}
                onChange={(e) => onCustomer(e.target.value)}
                list={customers.length ? listId : undefined}
                autoComplete="off"
            />
            {customers.length > 0 && (
                <datalist id={listId}>
                    {customers.map((name) => (
                        <option key={name} value={name} />
                    ))}
                </datalist>
            )}
            <Field
                field="external_number"
                label="Номер замовлення у замовника"
                hint="Необов'язково. Їхній номер, щоб обидві сторони казали про одне."
                error={errors.external_number}
                value={externalNumber}
                onChange={(e) => onExternalNumber(e.target.value)}
            />
            <DateField
                id={refusalAnchor('due_date')}
                label="Термін"
                hint="Раніший термін - раніше в чергу. Без терміну - в кінець черги."
                error={errors.due_date}
                value={due || null}
                min={todayKyivISO()}
                onChange={(iso) => onDue(iso ?? '')}
                onValidityChange={onTermReadable}
                onBlur={onLeave}
                labelClassName="pl-2 overline text-[13px]! sm:text-xs!"
                noteClassName="pl-2 text-[13px] sm:text-xs"
            />
            {dueNote && (
                <p
                    role="status"
                    className="m-0 pl-2 text-[13px] font-semibold text-warning sm:text-xs"
                >
                    {dueNote}
                </p>
            )}
        </section>
    );
}
