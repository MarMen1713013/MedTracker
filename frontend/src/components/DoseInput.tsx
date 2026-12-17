import React, { useState } from "react";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";

interface DoseInputProps {
  value: number;
  onChange: (value: number) => void;
  allowCustom?: boolean;
}

const FRACTIONS = [
  { label: "—", value: 0 },
  { label: "¼", value: 0.25 },
  { label: "⅓", value: 1 / 3 },
  { label: "½", value: 0.5 },
  { label: "⅔", value: 2 / 3 },
  { label: "¾", value: 0.75 },
];

export function DoseInput({ value, onChange, allowCustom = false }: DoseInputProps) {
  const [customPercent, setCustomPercent] = useState<string | null>(null);
  const whole = Math.floor(value);
  const fraction = value - whole;
  const nearest = FRACTIONS.reduce((best, item) =>
    Math.abs(fraction - item.value) < Math.abs(fraction - best.value) ? item : best
  );
  const isCustom = allowCustom && (
    customPercent !== null || Math.abs(fraction - nearest.value) > 0.00005
  );
  const percent = customPercent ?? (fraction > 0 ? String(Number((fraction * 100).toFixed(2))) : "");
  const fractionValue = isCustom ? fraction : nearest.value;

  const updateDose = (nextWhole: number, nextFraction: number) => {
    onChange(Number((nextWhole + nextFraction).toFixed(4)));
  };

  const handleFractionChange = (selected: string) => {
    if (selected === "custom") {
      setCustomPercent(percent);
    } else {
      setCustomPercent(null);
      updateDose(whole, Number(selected));
    }
  };

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-2">
        <Input
          aria-label="Parte intera"
          type="number"
          min="0"
          step="1"
          value={whole}
          onChange={(e) => updateDose(Math.max(0, parseInt(e.target.value, 10) || 0), fractionValue)}
          className="w-20"
        />
        <Select value={isCustom ? "custom" : String(nearest.value)} onValueChange={handleFractionChange}>
          <SelectTrigger aria-label="Frazione" className="w-24">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {FRACTIONS.map((f) => (
              <SelectItem key={f.label} value={String(f.value)}>
                {f.label}
              </SelectItem>
            ))}
            {allowCustom && <SelectItem value="custom">Altro</SelectItem>}
          </SelectContent>
        </Select>
        <span className="text-sm text-muted-foreground tabular-nums">
          = {(whole + fractionValue).toLocaleString("it-IT", { maximumFractionDigits: isCustom ? 4 : 2 })}
        </span>
      </div>
      {isCustom && (
        <label className="flex flex-wrap items-center gap-2 text-sm">
          Frazione di un’unità (%)
          <Input
            type="number"
            min="0.01"
            max="99.99"
            step="0.01"
            required
            value={percent}
            className="w-24"
            onChange={(e) => {
              const nextPercent = e.target.valueAsNumber;
              setCustomPercent(e.target.value);
              updateDose(whole, e.target.validity.valid ? nextPercent / 100 : 0);
            }}
          />
        </label>
      )}
    </div>
  );
}
