# Exploratory experiments

## Scope and objective

Initial experiments conducted on 24–26 November 2026 explored the behavior
of the four BioNoesis processing modes using human Annexin A2
(ANXA2, UniProt P07355, taxonomy ID 9606).

The objectives were to:

- Validate the four processing pipelines under real execution conditions.
- Compare model-only, documentary, structured, and hybrid retrieval strategies.
- Examine the relevance and fidelity of generated answers.
- Observe execution times and generation costs.
- Identify limitations and directions for further investigation.

The experiments constitute an initial exploratory case study rather than
a systematic scientific benchmark.

## Configuration and procedure

| Component | Configuration recorded for the experiments |
|---|---|
| Execution | Local CPU, Python 3.12 in a Conda environment |
| Generation | Ollama, `qwen3.5:2b`, thinking disabled, non-streaming |
| Shared generation options | English explicitly requested for the main comparison; default 300-second timeout and 1,024 output-token limit |
| Embeddings | `intfloat/multilingual-e5-small`, normalized embeddings, cosine ranking |
| Literature | Europe PMC abstracts; up to 10 records and 5 ranked passages; 500-character chunks |
| Structured evidence | UniProt human entry; annotations and GO/Reactome cross-references |
| Structured context | 6,000-character selection budget; language prefix added afterward |
| Hybrid context | 6,000 characters including language prefix; initial equal evidence allocation, then unused-space reassignment |

Exact hardware specifications, Ollama version, immutable model revisions, and a
complete dependency snapshot were not recorded in the experimental summary.
The application does not set a generation seed or explicitly override the model's
sampling defaults. Sources were live, not frozen snapshots.

The common question was:

> What is the role of ANXA2 in fibrinolysis?

The commands are provided in the [README](../README.md#usage). The hybrid result
came from an earlier integration run; three additional successful runs supplied
the direct, document, and graph results. They were not repeated measurements under
fully controlled conditions. Preliminary runs also explored subcellular locations,
language behavior, unavailable clinical-dose information, and invalid identifiers.

## Quantitative observations

| Metric | Direct | Document | Graph | Hybrid |
|---|---:|---:|---:|---:|
| Pipeline wall-clock duration (s) | 87.08 | 81.88 | 110.98 | 139.36 |
| Ollama total duration (s) | 87.07 | 42.77 | 110.78 | 93.11 |
| Remaining pipeline time (s) | 0.01 | 39.11 | 0.20 | 46.25 |
| Generated tokens | 671 | 175 | 264 | 264 |
| Output generation speed (tokens/s) | 8.32 | 8.16 | 7.70 | 7.61 |
| Documentary passages included | 0 | 5 | 0 | 4 |
| Structured annotations included | 0 | 0 | 19 | 6 |

Pipeline duration excludes the preliminary Ollama availability/model check.
Remaining time is calculated as pipeline duration minus Ollama total duration;
it is **not** a separately measured retrieval stage. Output speed uses Ollama's
output evaluation duration, not total Ollama duration. These single-run times
must not be interpreted as statistically meaningful performance rankings.

The hybrid prompt contained 5,841 characters, retaining 4 of 5 ranked passages
and 6 of 69 retrieved annotations. The graph context retained 19 of 69 annotations.

A further document-mode execution failed with Europe PMC HTTP 503 after 30.61
seconds. This failed run is not included in the successful-run table.

## Evidence and qualitative observations

### Reference evidence

The UniProt functional annotation included in both structured contexts stated:

> Required for endothelial cell surface plasmin generation and may support
> fibrinolytic surveillance and neoangiogenesis (By similarity).

Source: [UniProt Consortium, ANXA2 / P07355](https://www.uniprot.org/uniprotkb/P07355/entry),
as retrieved during the experiments. This short excerpt is reproduced unmodified
under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/); the live entry may change.
The evidence qualifier **“By similarity”** matters and should not be lost in an answer.

The graph context also retained a cross-reference to
[Reactome R-HSA-75205, Dissolution of Fibrin Clot](https://reactome.org/content/detail/R-HSA-75205).
It was not retained in the hybrid context. Reactome itself was not queried by the
prototype. These references supported qualitative inspection; they were not an
exhaustive, independently validated ground truth.

### Literature selection

Document and hybrid retrieval returned the same 10 records in the same order and
constructed 36 passages. The five ranked passages came from three publications:

| PMID | Publication | Passage scores |
|---|---|---|
| [40234383](https://europepmc.org/article/MED/40234383) | ANXA2 in cancer: aberrant regulation of tumour cell apoptosis and its immune interactions | 0.913; 0.883 |
| [42861417](https://europepmc.org/article/MED/42861417) | Multipath interaction network of annexin A2: multifaceted regulation and translational perspectives in neurological diseases | 0.906; 0.876 |
| [36159852](https://europepmc.org/article/MED/36159852) | Annexin A2 regulates Mycoplasma bovis adhesion and invasion to embryo bovine lung cells affecting molecular expression essential to inflammatory response | 0.881 |

Hybrid retained the first four ranked passages. Titles suggest imperfect targeting
of fibrinolysis and include a non-human study, but the exact passage contents were
not available in the analyzed traces. Their actual relevance and the document
answer's fidelity therefore cannot be established from this summary. High semantic
scores are not evidence that a passage answers the biological question.

### Answers

| Mode | Qualitative observation in this comparison |
|---|---|
| `direct` | Produced a long answer minimizing ANXA2's role and assigning a central plasmin-generation role to ANXA5, conflicting with the UniProt annotation used for subsequent analysis. No external evidence was retrieved in this mode. |
| `document` | Stated that the supplied passages were insufficient. Abstention may have been justified, but this cannot be confirmed without the exact passages. |
| `graph` | Identified the role in endothelial surface plasmin generation and possible fibrinolytic surveillance. It was the most relevant answer in this comparison, but insufficiently preserved “By similarity”, did not exploit the Reactome reference, and included questionable secondary wording. |
| `hybrid` | Claimed that the supplied evidence could not determine ANXA2's role, despite the functional annotation in its context. This was an unjustified abstention; repetition was also observed. |

These are informal qualitative assessments, not scores from a predefined rubric.
Earlier structured-mode runs had produced errors and unjustified abstention on a
related fibrinolysis question in French. The successful English graph answer here
does not establish reliable behavior across runs or languages.

## Interpretation

### Main observations

The initial comparison highlighted several observations:

- Structured biological knowledge supported a more relevant answer than
  model-only generation in this case.
- The presence of relevant evidence did not guarantee faithful generation.
- Combining documentary and structured knowledge did not improve the answer
  in this comparison.
- Longer generated answers were not necessarily more relevant.
- Context allocation influenced the amount and composition of retained evidence.

In particular, the hybrid mode failed to exploit a relevant functional
annotation that was successfully used by the graph mode.

### Explanatory hypotheses

Several factors may have contributed to the observed hybrid behavior:

- Competition between documentary and structured evidence for context space.
- Loss of additional structured annotations.
- Insufficiently targeted literature retrieval.
- Increased complexity of the combined prompt.
- Variability in language model generation.

The relevant functional annotation was retained in the hybrid context,
indicating that annotation loss alone cannot explain the observed failure.

These hypotheses require further investigation through controlled experiments,
repeated measurements, and ablation studies.

## Experimental limitations

The initial study was limited to:

- One protein and one generation model.
- One question common to all four processing modes.
- Partial coverage of biological question types.
- No systematic repetitions or controlled ablation studies.
- No frozen corpus or formal reference-answer dataset.
- No quantitative quality assessment or independent expert evaluation.
- No detailed memory or energy measurements.
- No live validation of full-text retrieval.

Full generated answers, raw execution traces, and exact documentary contexts
are not distributed with this summary.

The documented procedure can be repeated, but exact results are not guaranteed
because of evolving external sources, model revisions, dependencies, sampling
behavior, model/runtime caching, and hardware differences.

## Research perspectives

The initial observations motivate several directions for further investigation:

- Question-guided retrieval and evidence selection.
- Enrichment and integration of structured biological knowledge.
- Alternative context representations and allocation strategies.
- Improved integration of documentary and structured evidence.
- Comparison of language models with different sizes and capabilities.
- Systematic evaluation using frozen datasets and repeated experiments.
- Analysis of computational and energy costs.

Future evaluation should distinguish retrieval relevance, species alignment,
evidence qualifiers, claim fidelity, citation accuracy, justified abstention,
and resource consumption.

These directions represent future research objectives rather than implemented
features or established scientific conclusions.
