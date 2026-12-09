import type { ReactNode } from 'react';

import { Button } from '@/components/ui';
import type { Variant } from './runCardType';
import { StationButton } from './StationButton';

/**
 * What the run card and its «Вийшли не всі» picker share («ДР-2», «ДР-4»):
 * the two variants' type and the one press that is the station's button on
 * the wall and the app's on the phone.
 */

interface ActionProps {
    variant: Variant;
    tone: 'primary' | 'outline';
    onClick: () => void;
    disabled?: boolean;
    isLoading?: boolean;
    className?: string;
    pressed?: boolean;
    children: ReactNode;
}

/** One press on the card: the station's button on the wall, the app's on the phone. */
export function Action({ variant, tone, pressed, className = '', ...rest }: ActionProps) {
    if (variant === 'station') {
        return <StationButton tone={tone} aria-pressed={pressed} className={className} {...rest} />;
    }
    return (
        <Button
            variant={tone === 'primary' ? 'primary' : 'secondary'}
            size="lg"
            aria-pressed={pressed}
            className={`w-full ${className}`}
            {...rest}
        />
    );
}
