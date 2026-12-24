# Solutions

Imagine dissolving a spoonful of sugar in water. The crystals disappear, but the sugar molecules remain distributed throughout the water. A sample from the top has the same composition as one from the bottom once mixing is complete. This uniformity makes the mixture a **solution**. A suspension of sand in water fails that test.

### 1. Choose the right measure of concentration

The **solvent** determines the physical state of the solution and is usually the component present in greater amount. A **solute** is a substance dissolved in it. The distinction matters because some concentration units use the whole solution and others use only the solvent.

| Quantity | What you divide | Useful clue |
|---|---|---|
| Mass percentage | Mass of solute by mass of solution, then multiply by 100 | Both masses must use the same unit |
| Mole fraction $x_i$ | Moles of component i by total moles | All mole fractions add to one |
| Molarity $M$ | Moles of solute by litres of solution | Changes when volume changes on heating |
| Molality $m$ | Moles of solute by kilograms of solvent | Useful for freezing and boiling calculations |
| Parts per million | Mass fraction multiplied by $10^6$ for a mass-based value | Useful for very dilute mixtures |

**Try one mixture three ways.** Dissolve 18 g of glucose, molar mass 180 g/mol, in 180 g of water. You have 0.10 mol of glucose and 10 mol of water. Glucose mole fraction is $0.10/10.10=0.00990$. Molality is $0.10/0.180=0.556$ mol/kg. Mass percentage is $100(18/198)=9.09\%$. You cannot calculate molarity yet because the final volume was never given.

### 2. What limits how much dissolves?

At a fixed temperature, a saturated solution in contact with excess solid reaches a dynamic equilibrium. Particles still leave the crystal and rejoin it at equal rates. If dissolving absorbs heat, raising the temperature generally increases solubility. The trend can reverse for an exothermic dissolution.

For a gas, imagine a sealed bottle of soda. High carbon dioxide pressure above the liquid maintains a higher dissolved concentration. Opening the cap lowers the pressure and bubbles escape. **Henry’s law** expresses this as $p=K_H x$, where p is the gas's partial pressure and x its mole fraction in solution. At the same pressure a larger $K_H$ gives a smaller x. Most gases become less soluble in water when it is warmed.

### 3. Predict vapour pressure from composition

In a closed container some liquid molecules enter the vapour and others return. At equilibrium the vapour exerts a pressure. For an ideal mixture of two volatile liquids, each contributes a partial pressure proportional to its mole fraction in the liquid.

$$P=x_A P_A^\circ+x_B P_B^\circ$$

The superscript denotes the pure liquid at the same temperature. If A has mole fraction 0.3 and pure vapour pressure 100 torr, while B has 0.7 and 50 torr, their contributions are 30 and 35 torr. Total pressure is 65 torr. The **vapour** mole fraction of A is 30/65, about 0.46. The vapour is richer in the more volatile component than the liquid was.

### 4. Use intermolecular attraction to predict deviations

An ideal solution follows Raoult’s law across the composition range. Unlike interactions resemble like interactions, so mixing has essentially zero enthalpy change and zero volume change.

- **Positive deviation.** Unlike attractions are weaker. Molecules escape more readily and pressure lies above the ideal prediction. Ethanol and acetone illustrate this behaviour.
- **Negative deviation.** Stronger unlike attractions hold molecules in the liquid. Acetone and chloroform form favourable hydrogen bonds and pressure falls below the prediction.

A sufficiently large deviation can produce an **azeotrope**. At that composition the liquid and vapour have identical compositions. Simple fractional distillation then cannot enrich either component further.

### 5. Connect four properties to one particle count

A nonvolatile solute lowers solvent vapour pressure. Boiling occurs when vapour pressure reaches external pressure, so the solution must now be heated further. Freezing occurs at a lower temperature because the liquid solution is stabilised relative to pure solid solvent.

| Effect | Dilute solution relation | Interpretation |
|---|---|---|
| Relative vapour pressure lowering | $(P^\circ-P)/P^\circ=x_{\rm solute}$ | Ideal binary mixture with a nonvolatile molecular solute |
| Boiling point elevation | $\Delta T_b=iK_bm$ | Add this rise to the pure boiling point |
| Freezing point depression | $\Delta T_f=iK_fm$ | Subtract this drop from the pure freezing point |
| Osmotic pressure | $\pi=iMRT$ | Use molarity and absolute temperature |

**Osmosis** is net movement of solvent through a membrane permeable to solvent but impermeable to solute. At equal external pressures it moves from the more dilute side towards the more concentrated side. Osmotic pressure is the extra pressure needed on the solution side to stop that flow. Greater applied pressure can reverse it, which is the basis of reverse osmosis.

### 6. Infer association or dissociation from an experiment

The van ’t Hoff factor i compares the observed colligative change with the change calculated for an equal amount of undissociated solute. If one formula unit splits into two ions, complete ideal dissociation gives i = 2. If molecules pair completely into dimers, two particles become one and i = 0.5.

For a solute forming n particles per formula unit with fraction α dissociated, $i=1+\alpha(n-1)$. If calcium chloride gives i = 2.5 in this model, n = 3 and $\alpha=(2.5-1)/2=0.75$. That corresponds to 75% dissociation under the stated assumptions.

**Molar mass check.** A greater particle count produces a larger depression. A calculation that assumes intact molecules interprets this as more moles in the same mass and therefore gives a molar mass that is too small. Association reverses the error.
