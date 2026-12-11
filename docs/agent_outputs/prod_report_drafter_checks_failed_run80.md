# Situation Report — Socal Fire (00001014)

> **AI-drafted, not yet approved.** Decision support only: not for dispatch, safety, insurance or legal decisions. Every number was checked against the stored records before this draft was shown.

## Summary

The system assessed fire damage dated 2018-11-14 in the Socal Fire (00001014) area. 55 structures were found, of which 29 are destroyed and 0 have major damage. There are 7 area alerts.

## Coverage and areas not assessed

The system assessed 74% of the structures found. 14 structures need a person's review. The before-image covers 99% of the area. The system did not decline to assess this area.

## Area alerts

All 7 alerts are high severity and in draft status; none are dismissed or retracted. Alert 1: 758 m² of severely damaged roof, high severity, draft, centred at 34.0335, −118.82123. Alert 2: 716 m² of severely damaged roof, high severity, draft, centred at 34.03233, −118.82136. Alert 3: 474 m² of severely damaged roof, high severity, draft, centred at 34.03264, −118.82013. Alert 4: 442 m² of severely damaged roof, high severity, draft, centred at 34.03166, −118.82342. Alert 5: 416 m² of severely damaged roof, high severity, draft, centred at 34.03396, −118.82324. Alert 6: 329 m² of severely damaged roof, high severity, draft, centred at 34.03185, −118.81917. Alert 7: 275 m² of severely damaged roof, high severity, draft, centred at 34.03007, −118.82211.

## Model and limits

The model used is the Siamese U-Net, 80 epochs (pre + post), with a test xview2 score of 0.591. Every alert is a draft until a person confirms it; nothing is published or dispatched by the system. The system must not be used for dispatch, casualty or population estimates, structural-safety or habitability determinations, insurance or legal decisions, or road-access statements. Known limits include that quality on disasters not seen in training is not yet measured, minor damage is the weakest class, counts are structures not buildings, and position on a street map can be off by tens of metres.
