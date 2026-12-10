/** The run card's two variants and their type («ДР-2»), shared with the «ДР-4» picker. */

export type Variant = 'station' | 'phone';

/** The type of each variant: the wall's vmin scale, the phone's fixed sizes. */
export const TYPE = {
    station: {
        body: 'text-st-body',
        header: 'text-st-header',
        title: 'text-st-title',
        big: 'text-st-serial',
        gap: 'gap-[1.5vmin]',
        pad: 'px-[2.5vmin] py-[2vmin]',
    },
    phone: {
        body: 'text-sm',
        header: 'text-lg',
        title: 'text-2xl',
        big: 'text-base',
        gap: 'gap-4',
        pad: 'p-5',
    },
} as const;
