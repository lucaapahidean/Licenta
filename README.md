<div align="center">

# Sistem Informatic Integrat pentru Managementul Învățării și al Evaluării în Activitățile Didactice Universitare

**O platformă web *cloud-native*, nativă pentru Kubernetes, care reunește furnizarea la cerere de medii de dezvoltare containerizate cu evaluarea automată și reproductibilă a temelor de programare.**

*Academia Tehnică Militară „Ferdinand I” · Facultatea de Sisteme Informatice și Securitate Cibernetică*

`Kubernetes` · `DevContainer` · `FastAPI` · `React` · `VS Code Server` · `Evaluare automată` · `MOSS` · `Safe Exam Browser` · `Inteligență artificială`

</div>

---

## Cuprins

- [Rezumat](#rezumat)
- [Caracteristici principale](#caracteristici-principale)
- [Arhitectura sistemului](#arhitectura-sistemului)
- [Infrastructura de execuție](#infrastructura-de-execuție)
- [Medii de dezvoltare la cerere](#medii-de-dezvoltare-la-cerere)
- [Evaluarea automată](#evaluarea-automată)
- [Integritate academică](#integritate-academică)
- [Tutorele bazat pe inteligență artificială](#tutorele-bazat-pe-inteligență-artificială)
- [Review, arhivare, *backup* și recuperare](#review-arhivare-backup-și-recuperare)
- [Rezultate experimentale](#rezultate-experimentale)
- [Tehnologii folosite](#tehnologii-folosite)
- [Structura *repository*-ului](#structura-repository-ului)
- [Instalare și configurare](#instalare-și-configurare)
- [Verificare automată (CI)](#verificare-automată-ci)
- [Diseminare](#diseminare)
- [Autori](#autori)
- [Licență](#licență)

---

## Rezumat

Universitățile se confruntă cu provocări tot mai mari în asigurarea unui proces didactic
scalabil și consecvent în cadrul disciplinelor de programare, în special la cursurile tehnice
cu număr mare de studenți, unde eterogenitatea mediilor de dezvoltare locale și evaluarea
manuală afectează echitatea și eficiența.

Acest proiect propune arhitectura și prototipul unei **platforme web integrate, native pentru
Kubernetes**, care pune la dispoziția studenților medii de programare standardizate, accesibile
din *browser*, și susține evaluarea automată și reproductibilă a temelor. Sistemul folosește
Kubernetes pentru a crea, la cerere, instanțe Visual Studio Code izolate, definite de profesori
prin specificația **DevContainer**, și un microserviciu de gestiune dedicat, care supraveghează
întregul ciclu de viață al acestor medii: construiește imaginile de container, le stochează
într-un registru privat și provizionează instanțe individuale cu credențiale de acces unice.

Modulul de evaluare automată permite profesorilor să definească fluxuri de evaluare pe mai
multe etape — compilare, suite de teste cu punctare proporțională, analiză statică și scripturi
personalizate — executate în sarcini Kubernetes efemere și izolate, construite din **aceeași
imagine folosită la dezvoltare**, garantând astfel reproductibilitatea și echitatea. În jurul
acestui nucleu, platforma integrează detectarea plagiatului în codul sursă, un mecanism de
examinare securizată, un tutore socratic bazat pe inteligență artificială și un subsistem de
*backup* și recuperare.

<div align="center">
  <img src="img/flux-conceptual.png" alt="Fluxul conceptual al platformei" width="88%">
  <p><em>Fluxul conceptual al platformei: profesorul definește mediul și pachetul de evaluare, studentul rezolvă tema într-un mediu izolat accesibil din <em>browser</em>, iar soluția este evaluată automat pe aceeași imagine de container.</em></p>
</div>

> **Validare experimentală.** Pe un *cluster* OpenStack cu trei noduri, sistemul provizionează
> **treizeci de medii în mai puțin de un minut**, fără niciun eșec și cu o utilizare redusă a
> resurselor (sub 15 % din procesor și sub 10 % din memoria alocată).

---

## Caracteristici principale

| | Caracteristică | Descriere |
|---|---|---|
| 🖥️ | **Accesibilitate multi-platformă** | Medii de dezvoltare complet funcționale în *browser*, fără nicio instalare locală. |
| 📦 | **Medii reproductibile (DevContainer)** | Profesorul definește mediul printr-un `Dockerfile` și un `devcontainer.json`; imaginea rezultată este identică pentru toți studenții. |
| ⚖️ | **Echitate dev = eval** | Evaluarea rulează pe **exact aceeași imagine** de container folosită la dezvoltare, eliminând disputele de notare. |
| 🧪 | **Evaluare automată pe etape** | Flux configurabil: compilare, suită de teste cu punctare proporțională, analiză statică și etape personalizate. |
| 🔍 | **Detectarea plagiatului** | Modul dedicat bazat pe serviciul MOSS (*Measure Of Software Similarity*). |
| 🔒 | **Examinare securizată** | Integrare cu Safe Exam Browser (SEB) și control al ieșirii din rețea (*egress*) per temă. |
| 🤖 | **Tutore socratic cu IA** | Extensie VS Code cu trei variante de completare, provocări pedagogice și feedback ancorat în materialele cursului (RAG). |
| 🗄️ | **Fiabilitate și persistență** | Subsistem de *backup* și recuperare (Velero, MinIO, *rclone*, Amazon S3). |
| ☸️ | **Scalabilitate orizontală** | Fiecare mediu și fiecare evaluare este o resursă Kubernetes standard, distribuibilă pe oricâte noduri. |
| 🔁 | **Portabilitate** | Se bazează exclusiv pe primitive standard ale Kubernetes, fără definiții de resurse personalizate. |

---

## Arhitectura sistemului

Arhitectura sistemului este structurată în jurul unei separări clare între **gestionarea
fluxului didactic** și **orchestrarea infrastructurii**. Această separare se materializează în
două servicii care pot fi lansate, dezvoltate și scalate independent, comunicând prin interfețe
REST peste DNS-ul intern al *cluster*ului.

- **Platforma de învățare** (*Learning Platform*) — o aplicație web *full-stack* (React +
  FastAPI + PostgreSQL) responsabilă de autentificare, cursuri, teme, grupe, înscrieri,
  încărcări și notificări. Mediul VS Code este încorporat direct în pagina temei printr-un
  *iframe*.
- **VS Code Manager** — un microserviciu FastAPI care încapsulează în întregime dialogul cu
  API-ul Kubernetes: construiește imaginile, provizionează și demontează mediile, administrează
  registrul privat și orchestrează sarcinile de evaluare.

<div align="center">
  <img src="img/arhitectura-platforma.png" alt="Arhitectura platformei web" width="70%">
  <p><em>Platforma web: <em>frontend</em> cu mediul VS Code încorporat, <em>backend</em> FastAPI și persistență PostgreSQL. Comunicarea cu managerul se face prin DNS-ul intern al <em>cluster</em>ului.</em></p>
</div>

Managerul (*VS Code Manager*) constituie **interfața exclusivă** către *cluster* și îndeplinește
patru categorii de responsabilități:

<div align="center">
  <img src="img/vscode-manager.png" alt="Responsabilitățile VS Code Manager" width="88%">
  <p><em>Cele patru responsabilități ale componentei VS Code Manager: construirea imaginilor (Docker-in-Docker + CLI DevContainer), furnizarea mediilor, administrarea registrului privat și orchestrarea sarcinilor de evaluare efemere.</em></p>
</div>

---

## Infrastructura de execuție

Sistemul rulează pe un *cluster* Kubernetes găzduit pe infrastructura **OpenStack** a
instituției, cu trei noduri (un plan de control și doi lucrători) pe Fedora 42, inițializat cu
`kubeadm`, folosind **CRI-O** ca mediu de execuție a containerelor și **Flannel** ca CNI.
Expunerea către exterior se face printr-un *controller* NGINX Ingress în mod `hostNetwork`, cu
terminare TLS. Un registru Docker privat rulează în *cluster*, iar un tunel VPN dedicat oferă
serviciului de inteligență artificială acces la modelul de limbaj auto-găzduit.

Deși implementarea vizează această configurație OpenStack, sistemul folosește **exclusiv
primitive standard ale Kubernetes** (*Deployment*, *Job*, *Service*, *Ingress*,
*PersistentVolumeClaim*, *ConfigMap*, *Secret*, RBAC), fără definiții de resurse personalizate,
ceea ce îl face portabil pe distribuții gestionate de furnizori de *cloud*.

<div align="center">
  <img src="img/infrastructura.png" alt="Topologia infrastructurii OpenStack" width="95%">
  <p><em>Topologia <em>cluster</em>ului pe infrastructura OpenStack: nodurile de plan de control și lucrătoare, <em>controller</em>ul de intrare în rețea în mod <code>hostNetwork</code>, registrul privat de imagini și tunelul VPN pentru accesul la modelul de limbaj.</em></p>
</div>

---

## Medii de dezvoltare la cerere

Ciclul de viață al unui mediu de dezvoltare parcurge trei etape:

1. **Define** — Profesorul definește mediul prin specificația DevContainer (un `Dockerfile` care
   stabilește sistemul de operare și lanțul de instrumente și un `devcontainer.json` care declară
   extensiile și setările editorului).
2. **Build** — Un *Job* Docker-in-Docker construiește imaginea de container, incluzând VS Code
   Server, extensiile, lanțul de instrumente și codul de start. Toate resursele sunt „coapte” în
   imagine, eliminând orice descărcare la prima lansare.
3. **Serve** — La lansare, managerul provizionează resursele necesare (*Deployment*, *Service*,
   *Ingress*, *PVC*, *ConfigMap*), iar studentul lucrează în *browser*, direct în pagina temei.

<div align="center">
  <img src="img/build-imagine.png" alt="Crearea unei imagini de container" width="80%">
  <p><em>Crearea unei noi imagini de container din arhiva mediului de lucru și încărcarea acesteia în registrul privat, din interfața profesorului.</em></p>
</div>

<div align="center">
  <img src="img/workspace-student.png" alt="Mediul de lucru al studentului" width="85%">
  <p><em>Vederea mediului de lucru al studentului: cadrul încorporat cu VS Code Server rulează în interiorul paginii temei, punând la dispoziție lanțul de instrumente definit prin DevContainer, fără nicio instalare locală.</em></p>
</div>

---

## Evaluarea automată

Modulul de evaluare automată este proiectat în jurul unui flux în trei faze: **definirea
pachetului de evaluare**, **salvarea stării spațiului de lucru** și **execuția în sarcini
efemere**. Un pachet de evaluare (`pipeline.json` + `tests/` + `scripts/`) definește o secvență
ordonată de etape, fiecare cu un tip, o alocare de puncte, un termen-limită și un eventual
indicator de etapă obligatorie. Sunt susținute **patru tipuri de etape**:

- **Compilare** (*build*) — execută o comandă de compilare și verifică un cod de ieșire nul.
- **Suită de teste** (*test-suite*) — rulează binarul pentru fiecare pereche intrare/ieșire, cu
  **punctare proporțională** (`round(puncte × trecute / total, 2)`) și comparatoare configurabile.
- **Analiză statică** (*lint*) — execută o verificare de stil sau de standarde de codare.
- **Etapă personalizată** (*custom*) — execută un script arbitrar furnizat de profesor (de
  exemplu, analiză de memorie cu Valgrind), cu diagnostice bogate prin ieșire JSON.

Când un student trimite o soluție, starea directorului `/workspace` este salvată direct din
*pod*-ul în execuție (prin API-ul de *exec* al Kubernetes), iar evaluarea rulează într-o **sarcină
efemeră izolată**, construită din aceeași imagine DevContainer. Un mecanism strict de izolare
împiedică codul studentului să citească testele ascunse: pachetul profesorului este montat
într-un director `0700` deținut de `root`, iar etapele controlate de student rulează sub un
utilizator neprivilegiat.

<div align="center">
  <img src="img/evaluare-flux.png" alt="Diagrama de activități a sarcinii de evaluare" width="90%">
  <p><em>Diagrama de activități a sarcinii efemere de evaluare: pregătirea testelor într-un director privat, orchestrarea etapelor, execuția codului studentului sub utilizator neprivilegiat și generarea raportului structurat.</em></p>
</div>

Executorul parcurge etapele secvențial, aplicând termene-limită per etapă și per test, și emite
un raport JSON structurat cu starea per etapă, punctele obținute, rezultatele la nivel de test și
fragmente de diferență pentru cazurile eșuate.

<div align="center">
  <img src="img/raport-evaluare.png" alt="Raportul de evaluare" width="85%">
  <p><em>Raportul de evaluare pe etape: etapa de compilare, suita de teste cu punctaj proporțional și diferențe pentru testele eșuate, așa cum este prezentat în interfață.</em></p>
</div>

---

## Integritate academică

### Detectarea plagiatului (MOSS)

Integritatea academică este susținută printr-un modul de detecție a plagiatului bazat pe
serviciul **MOSS**. Pentru fiecare temă, managerul colectează instantaneele soluțiilor
studenților și, la cererea profesorului, creează o sarcină Kubernetes dedicată care transmite
fișierele serviciului MOSS. Raportul de similaritate (perechile de soluții cu grad ridicat de
asemănare și pasajele comune) este parsat, persistat și prezentat profesorului, iar o eventuală
alertă generează o notificare.

<div align="center">
  <img src="img/raport-moss.png" alt="Raportul de similaritate MOSS" width="90%">
  <p><em>Raportul de similaritate MOSS, așa cum este prezentat profesorului: perechile de soluții cu grad ridicat de asemănare și procentele de similaritate.</em></p>
</div>

### Examinarea securizată (Safe Exam Browser)

Pentru scenariile de examen, sistemul integrează **SEB**, un mediu de examinare securizat care
restricționează accesul studentului la resurse din afara examenului. Profesorul poate marca o temă
ca necesitând SEB; nucleul aplicativ verifică antetele `X-SafeExamBrowser-*` ale cererilor,
comparându-le cu cheia de configurare (*Config Key*) și cheile de examen ale *browser*ului
(*Browser Exam Keys*), și refuză orice alt *browser*. Suplimentar, ieșirea din rețea (*egress*)
poate fi controlată per temă, la nivel de *kernel*, printr-un *container* de inițializare cu
capabilitatea `NET_ADMIN`.

<div align="center">
  <img src="img/examinare-seb.png" alt="Fluxul de examinare securizată cu SEB" width="92%">
  <p><em>Fluxul de examinare securizată cu Safe Exam Browser: verificarea antetelor față de <em>Config Key</em> / <em>Browser Exam Key</em>, lansarea mediului de examen și înregistrarea finalizării (lock-out).</em></p>
</div>

<div align="center">
  <img src="img/setari-tema.png" alt="Setările de examinare securizată ale unei teme" width="55%">
  <p><em>Setările unei teme: imaginea mediului, termenul-limită, accesul la internet, directorul partajat și activarea examinării securizate (SEB).</em></p>
</div>

---

## Tutorele bazat pe inteligență artificială

Platforma integrează, opțional și per temă, o extensie VS Code de învățare asistată de
inteligență artificială, concepută ca un **tutore socratic**. Spre deosebire de un asistent care
oferă răspunsuri complete, extensia transformă completarea de cod într-un exercițiu de reflecție:
la fiecare invocare produce **trei variante distincte de completare**, fiecare însoțită de o
**provocare pedagogică**, iar ulterior un feedback corectiv după ce studentul răspunde.

Stratul agentic este construit cu **Google ADK** și se sprijină pe un model **Gemma 4**
auto-găzduit (expus prin *vLLM*). Trei agenți își împart sarcinile — *planner*, *provocateur* și
*feedback* — în timp ce completarea propriu-zisă de cod se face printr-un apel *fill-in-the-middle*
către modelul `gpt-4.1-mini`. Feedbackul este ancorat determinist în materialele de curs printr-un
mecanism **RAG** (Chroma + `text-embedding-3-small`), cu citări care deschid PDF-ul la pagina
relevantă. Un intermediar găzduit în *cluster* injectează cheia OpenAI pe partea de server, astfel
încât aceasta nu ajunge niciodată în *pod*-ul studentului.

<div align="center">
  <img src="img/tutore-ai.png" alt="Arhitectura extensiei de învățare asistată de IA" width="92%">
  <p><em>Arhitectura extensiei <em>ai-learning</em>: stratul agentic ADK peste Gemma 4, completarea inline FIM (gpt-4.1-mini) și ancorarea RAG per temă în materialele cursului.</em></p>
</div>

---

## Review, arhivare, *backup* și recuperare

După închiderea unei teme, profesorul poate analiza soluțiile studenților printr-un flux de
**review**: fiecare rezolvare este arhivată într-un depozit de obiecte **MinIO**, iar un singur
*pod* de *review* per profesor și temă este reîncărcat, prin schimbarea conținutului, cu oricare
dintre rezolvările stocate — evitând astfel proliferarea de resurse.

<div align="center">
  <img src="img/panou-review.png" alt="Panoul de review al profesorului" width="85%">
  <p><em>Panoul de <em>review</em> al profesorului: lista studenților și istoricul încărcărilor unei teme închise, cu deschiderea unui mediu de <em>review</em> restaurat din starea salvată.</em></p>
</div>

Persistența datelor este asigurată de aprovizionarea locală a volumelor, peste care sistemul
adaugă *backup*-uri la un moment dat: **Velero** salvează zilnic manifestele și volumele, o sarcină
periodică `pg_dump` exportă baza de date PostgreSQL, iar o sarcină `rclone` oglindește depozitul
MinIO către un depozit **Amazon S3** din afara *cluster*ului, pentru recuperare în caz de dezastru.

---

## Rezultate experimentale

Validarea a fost realizată pe *cluster*ul OpenStack de producție (un plan de control și doi
lucrători cu 8 vCPU + 16 GiB RAM fiecare), folosind o imagine de laborator de programare în C
(Ubuntu 22.04 cu `gcc`, `gdb`, `valgrind`, `clangd`).

| Metrică | Valoare |
|---|---|
| Latența mediană *end-to-end* a unei lansări | **5,6 s** |
| Debit susținut la lansări concurente | **≈ 30 medii / minut** |
| 30 de lansări concurente | finalizate în **< 1 minut**, **0 eșecuri** |
| Utilizare de vârf a procesorului (2 lucrători) | **≈ 13 %** (2,06 vCPU) |
| Utilizare de vârf a memoriei | **≈ 7 %** (2,20 GiB) |

<div align="center">
  <img src="img/scalabilitate.png" alt="Curba de scalabilitate" width="70%">
  <p><em>Curba de scalabilitate: durata totală, latența mediană (p50) și latența p95 per instanță, în funcție de numărul de lansări concurente <em>N</em>.</em></p>
</div>

Latența mediană per instanță crește **sub-liniar** cu numărul de lansări concurente, iar costul
amortizat converge către aproximativ 1,9 s per lansare. Creșterea este dominată de așezarea la
coadă în interiorul Kubernetes, nu de saturarea resurselor nodurilor.

<div align="center">
  <img src="img/consum-resurse.png" alt="Utilizarea procesorului și a memoriei" width="70%">
  <p><em>Utilizarea procesorului și a memoriei pe cele trei noduri și însumat pe cei doi lucrători, în timpul seriei de 30 de lansări concurente.</em></p>
</div>

---

## Tehnologii folosite

| Strat | Tehnologii |
|---|---|
| **Nucleu aplicativ** | FastAPI, SQLModel, Pydantic, PostgreSQL, Alembic, autentificare JWT / OAuth2 |
| **Interfață web** | React, TypeScript, TanStack Router, TanStack Query, Vite |
| **Orchestrare și infrastructură** | Kubernetes, CRI-O, Flannel, NGINX Ingress, registru Docker privat, OpenStack |
| **Medii de dezvoltare** | specificația DevContainer, CLI-ul DevContainer, Docker-in-Docker, VS Code Server |
| **Evaluare și integritate** | executor Python autonom, sarcini Kubernetes efemere, MOSS, Safe Exam Browser |
| **Inteligență artificială** | Google ADK, Gemma 4 (vLLM), OpenAI `gpt-4.1-mini`, Chroma, `text-embedding-3-small` |
| **Backup și recuperare** | Velero, MinIO, rclone, Amazon S3 |
| **Verificare și securitate (CI)** | GitHub Actions, pytest, ruff, mypy, Biome, Bandit, pip-audit, Trivy, gitleaks |

---

## Structura *repository*-ului

```text
.
├── benchmarks/                  # Scripturi de măsurare a performanței și scalabilității
│   ├── bench_launch.py          #   – latența de lansare per mediu
│   ├── bench_resource_usage.sh  #   – consumul de resurse al nodurilor
│   └── plot_scaling.py          #   – curba de scalabilitate
├── client/                      # Exemple de teme definite prin DevContainer
│   ├── c-assignment/            #   – laborator C (workspace + evaluare + soluție)
│   ├── cpp-assignment/          #   – laborator C++
│   ├── my-project/              #   – exemplu de proiect
│   └── client.py                #   – client de linie de comandă pentru manager
├── server/                      # Codul și configurarea părții de server
│   ├── learning-platform/       #   – platforma de învățare (backend FastAPI + frontend React)
│   ├── vscode-manager-src/      #   – microserviciul VS Code Manager
│   ├── k8s-manifests/           #   – manifeste Kubernetes (registru, MinIO, tunel VPN, cronjob-uri etc.)
│   ├── registry-setup/          #   – configurarea registrului privat
│   ├── backup-setup/            #   – configurarea subsistemului de backup
│   ├── vpn-tunnel-setup/        #   – configurarea tunelului VPN pentru modelul de limbaj
│   └── *.md                     #   – ghiduri de instalare (vezi mai jos)
├── img/                         # Diagramele și capturile de ecran folosite în acest README
├── .github/workflows/ci.yml     # Fluxul de integrare continuă
└── LICENSE
```

---

## Instalare și configurare

Punerea în funcțiune a sistemului este documentată pas cu pas în ghidurile dedicate din directorul
`server/`. Ordinea recomandată de parcurgere:

| Ghid | Conținut |
|---|---|
| [`server/openstack-setup.md`](server/openstack-setup.md) | Provizionarea *cluster*ului Kubernetes pe infrastructura OpenStack. |
| [`server/registry-setup/`](server/registry-setup) | Registrul Docker privat din *cluster*. |
| [`server/vscode-setup.md`](server/vscode-setup.md) | Managerul VS Code și fluxul mediilor de dezvoltare. |
| [`server/platform-setup.md`](server/platform-setup.md) | Platforma de învățare (*backend* + *frontend*). |
| [`server/ai-learning-setup.md`](server/ai-learning-setup.md) | Tutorele bazat pe inteligență artificială (ADK, Gemma, RAG). |
| [`server/vpn-tunnel-setup.md`](server/vpn-tunnel-setup.md) | Tunelul VPN către modelul de limbaj auto-găzduit. |
| [`server/submissions-storage-setup.md`](server/submissions-storage-setup.md) | Stocarea rezolvărilor și fluxul de *review* (MinIO). |
| [`server/backup-setup.md`](server/backup-setup.md) | Subsistemul de *backup* și recuperare (Velero, *rclone*, S3). |
| [`server/testing-ci-setup.md`](server/testing-ci-setup.md) | Fluxul de integrare continuă și testare. |

> **Notă.** Fișierul [`setup.md`](setup.md) din rădăcină este un ghid inițial (dezvoltare locală
> cu mașini virtuale) și este considerat *depășit*; ghidurile de referință sunt cele din `server/`.

---

## Verificare automată (CI)

Proiectul include un flux automat de verificare a calității și a securității codului, construit cu
**GitHub Actions**. Fluxul se declanșează la fiecare *push* și *pull request* și are exclusiv rol de
verificare și raportare (nu efectuează instalarea în *cluster*).

| Sarcină | Rol | Regim |
|---|---|---|
| `backend-test` | Suită de teste `pytest` (unitare și de integrare) pe PostgreSQL 16, cu raport de acoperire (65 %) | blocant |
| `backend-quality` | Analiză de stil și de tip cu `ruff` și `mypy` pe *backend* | informativ |
| `frontend` | Verificare de tip (`tsc`), *build* de producție și verificare de stil cu Biome | blocant |
| `sast-bandit` | Analiză statică de securitate cu Bandit | mixt |
| `dependency-audit` | Audit al dependențelor Python cu `pip-audit` | informativ |
| `trivy` | Scanare de dependențe, `Dockerfile`, manifeste Kubernetes și secrete | informativ |
| `secret-scan` | Scanarea secretelor din întregul istoric git cu `gitleaks` | blocant |

---

## Diseminare

Rezultate intermediare ale acestui proiect au fost prezentate la conferințe internaționale și în
cadrul unui concurs național studențesc:

- **EDULEARN25** (Palma) — *Containerized Environments for Computer Engineering Education*,
  publicat în volumul EDULEARN25 Proceedings (IATED, 2025). ✅ *publicat*
- **IEEE DEMOcon 2026** (Timișoara) — *Architecting a Kubernetes-Native Platform for On-Demand
  Coding Environments and Automated Assessment in Higher Education*. ✅ *acceptat / in press*
- **CERC 2026** (București) — componenta de învățare asistată de IA — 🥇 **Premiul I**, secțiunea
  *Computer Engineering and AI*.
- **Concursul Național Studențesc „Traian Lalescu” 2026** (Craiova), secțiunea Informatică —
  🥇 **Premiul I**.

---

## Autori

| Rol | Nume |
|---|---|
| **Student absolvent** | Sd. Sg. Maj. Luca-Teodor Apahidean |
| **Coordonator științific** | Lect. Univ. Dr. Ștefania-Loredana Niță |

*Academia Tehnică Militară „Ferdinand I”, Facultatea de Sisteme Informatice și Securitate
Cibernetică — București, 2026.*

---

## Licență

Acest proiect este distribuit sub licența **MIT**. Consultați fișierul [`LICENSE`](LICENSE) pentru
textul integral.

Copyright © 2026 Luca Apahidean și Ștefania Niță.
