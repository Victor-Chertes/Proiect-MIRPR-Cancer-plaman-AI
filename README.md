# Detecția cancerului pulmonar din imagini CT

Proiect MIRPR 2026–2027. „Biopsie virtuală”: aplicație web în care medicul încarcă o
scanare CT a toracelui (volum NIfTI) și segmentarea tumorii, împreună cu vârsta și sexul
pacientului, iar un model AI estimează probabilitatea ca tumora să aibă mutația EGFR.

> **Etapa 5 (model integrat):** aplicația folosește cel mai bun model din etapa 4:
> regresie logistică pe 9 trăsături ale tumorii (dimensiune, densitate, claritatea
> marginii) + vârstă și sex, AUC 0.68 ± 0.09 în validare încrucișată 5×5.
> Modelul este reantrenat pe toți cei 142 de pacienți cu EGFR cunoscut de
> `software-solution/ml/export_model.py` și salvat în `software-solution/backend/models/`.
> KRAS nu este afișat: modelul de etapa 4 este sub nivelul șansei (AUC 0.36).

## Funcționalități

- încărcare scanare CT (NIfTI `.nii` / `.nii.gz`, DICOM `.dcm`, PNG/JPEG/…) sau caz demo
  (volum CT sintetic cu nodul și mască de segmentare, generat în browser);
- date clinice: cod pacient (opțional), vârstă, sex;
- vizualizare volum: planuri axial / coronal / sagital, navigare prin felii (slider sau
  rotița mouse-ului), ferestre pulmonar / mediastin, suprapunerea măștii de segmentare
  (încărcată ca NIfTI separat);
- rezultat EGFR: probabilitate, prag de decizie (Youden), pozitiv/negativ;
- măsurători pe tumoră (volum, diametru, densitate, componentă solidă / sticlă mată) și
  explicația scorului (contribuția fiecărui grup de trăsături);
- export raport JSON și PDF (din dialogul de printare);
- istoric al analizelor din sesiunea curentă.

## Echipa

- RazvanDard
- Victor-Chertes
- Ciocan-Ionut

## Arhitectură

```
┌──────────────┐  POST /api/predict   ┌──────────────┐        ┌──────────────────┐
│ React (Vite) │ ───────────────────▶ │ Flask API    │ ─────▶ │ model.predict()  │
│ CT + vârstă, sex│ ◀─────────────────── │ validation   │ ◀───── │ regresie logistică │
└──────────────┘  {biomarkers[]}    └──────────────┘        └──────────────────┘
```

## Structura proiectului

```
software-solution/
  backend/    API Flask (app.py), inferența (model.py), modelul exportat (models/)
  ml/         date, antrenare, trăsături comune (tumor_features.py)
  frontend/   aplicația React (Vite)
documentation/  raport și slide-uri (etapele următoare)
```

## Rulare locală

Backend (Python 3.10+):

```bash
cd software-solution/backend
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python app.py                    # http://127.0.0.1:5000
```

Frontend (Node 20+), într-un al doilea terminal:

```bash
cd software-solution/frontend
npm install
npm run dev                      # http://localhost:5173, /api e redirecționat către Flask
```

Alternativ, rulați `npm run build` în folderul frontend și deschideți
http://127.0.0.1:5000 (Flask servește și interfața).

## API

| Metodă | Rută           | Corp cerere                  | Răspuns |
| :----- | :------------- | :--------------------------- | :------- |
| GET    | `/api/health`  |                              | `{ status, model }` |
| POST   | `/api/predict` | `multipart/form-data`: `scan` (volum CT NIfTI, ≤ 200 MB), `mask` (segmentarea tumorii, NIfTI pe aceeași grilă), `age` (0–120), `sex` (`M`/`F`) | `{ biomarkers, explanation, measurements, performance, patient, model, filename, mask, timestamp }` |

`biomarkers` este o listă de `{ name, description, probability, threshold, positive }`.
