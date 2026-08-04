import React, { forwardRef, useId } from 'react';

export interface InputProps extends React.InputHTMLAttributes<HTMLInputElement> {
    label?: string;
    error?: string;
    inputSize?: 'sm' | 'md' | 'lg' | 'xl';
}

export const Input = forwardRef<HTMLInputElement, InputProps>(
    ({ label, error, inputSize = 'md', className = '', id, ...props }, ref) => {
        const generatedId = useId();
        const inputId = id || generatedId;

        const sizes = {
            sm: 'px-4 py-2.5 text-sm rounded-xl',
            md: 'px-5 py-3.5 text-base rounded-2xl',
            lg: 'px-6 py-4 text-[17px] rounded-[20px]',
            xl: 'px-8 py-5 text-[19px] rounded-[24px]'
        };

        // 🔥 ФІКС: Додано обов'язкові пробіли між ${sizes[inputSize]} та ${error...}, щоб класи не склеювались!
        return (
            <div className="flex flex-col gap-2 w-full">
                {label && (
                    <label htmlFor={inputId} className="text-xs text-[#a1a1aa] font-black uppercase tracking-wider pl-2">
                        {label}
                    </label>
                )}

                <input
                    ref={ref}
                    id={inputId}
                    className={`w-full border bg-[#121214] text-white outline-none focus:ring-0 transition-all placeholder:text-[#52525b] disabled:opacity-50 ${sizes[inputSize]} ${error ? 'border-red-500/50 focus:border-red-500 shadow-sm' : 'border-[#27272a] focus:border-[#eab308]/50 focus:shadow-[0_0_15px_rgba(234,179,8,0.1)]'} ${className}`}
                    {...props}
                />
            </div>
        );
    }
);

Input.displayName = 'Input';