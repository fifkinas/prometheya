import React, { forwardRef, useId } from 'react';

export interface InputProps extends React.InputHTMLAttributes<HTMLInputElement> {
    label?: string;
    error?: string;
    variant?: 'standard' | 'kiosk';
}

export const Input = forwardRef<HTMLInputElement, InputProps>(
    ({ label, error, variant = 'standard', className = '', id, ...props }, ref) => {
        // Генерируем уникальный ID для связки label и input
        const generatedId = useId();
        const inputId = id || generatedId;

        const baseStyles = "w-full outline-none transition-all duration-200 box-border";

        const variants = {
            standard: "px-5 py-4 text-lg rounded-2xl border-2 border-[#3f3f46] bg-[#18181b] text-white focus:border-[#eab308] focus:ring-4 focus:ring-[#eab308]/25 placeholder:text-[#a1a1aa] disabled:opacity-50 disabled:bg-[#09090b]",
            kiosk: "w-[140px] md:w-[180px] text-center text-4xl md:text-6xl font-extrabold text-white bg-[#18181b] border-2 border-[#3f3f46] rounded-2xl py-4 px-3 focus:border-[#eab308] focus:ring-4 focus:ring-[#eab308]/25 tabular-nums disabled:opacity-50 disabled:bg-[#09090b]"
        };

        // Если есть ошибка, перебиваем цвета рамки на красные
        const errorStyles = error ? "border-[#ef4444] focus:border-[#ef4444] focus:ring-[#ef4444]/25" : "";

        return (
            <div className="flex flex-col gap-2 w-full">
                {label && (
                    <label htmlFor={inputId} className="text-xs text-[#a1a1aa] font-extrabold uppercase tracking-wide">
                        {label}
                    </label>
                )}

                <input
                    ref={ref}
                    id={inputId}
                    className={`${baseStyles} ${variants[variant]} ${errorStyles} ${className}`}
                    {...props}
                />

                {error && (
                    <span className="text-[#ef4444] text-sm font-bold animate-pulse">
                        {error}
                    </span>
                )}
            </div>
        );
    }
);

Input.displayName = 'Input';