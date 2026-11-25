import { Fragment } from 'react';

/**
 * An order's number as a sign («У-9a» wave 2, P-167): «№» in the interface
 * face, the digits in the mono face with tabular figures, held together by a
 * non-breaking space. Set whole in the mono face, «№» is squeezed into one
 * cell and reads as a blot at 13–14 px.
 *
 * The text stays «№ 418» for search, copy and a screen reader.
 */
export function OrderNo({ id }: { id: number }) {
    return (
        <span className="whitespace-nowrap">
            <span className="font-sans">№</span>
            {'\u00a0'}
            <span className="font-mono tabular-nums">{id}</span>
        </span>
    );
}

/** «№ 38, № 40» — the orders a sentence names, each as a sign. */
export function OrderNos({ ids }: { ids: readonly number[] }) {
    return (
        <>
            {ids.map((id, index) => (
                <Fragment key={id}>
                    {index > 0 && ', '}
                    <OrderNo id={id} />
                </Fragment>
            ))}
        </>
    );
}
