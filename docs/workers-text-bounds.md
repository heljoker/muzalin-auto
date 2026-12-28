# Workers AI text reservation boundaries

The provider's full context includes input, reasoning and response. Both
GPT-OSS models have a 128,000-token context. At the published neuron rates,
multiplying the entire context by the higher rate and rounding up yields
8,728 and 3,491 neurons. The review helper reserves one additional neuron
to cover separate integer ceilings for input and output. The provider's
actual rounding and billing treatment of reasoning have not been verified.
This is a conservative estimate under the documented context and rates.

| Model | Input/output neurons per million | Review reserve per attempt | Attempts with 9,000 available | Attempts after 4,500 reserved for images |
| --- | ---: | ---: | ---: | ---: |
| GPT-OSS 120B | 31,818 / 68,182 | 8,729 | 1 | 0 |
| GPT-OSS 20B | 18,182 / 27,273 | 3,492 | 2 | 1 |

These counts assume the account opens with its full free allowance and keep
1,000 neurons untouched. Three Shorts per day already require at least
three text attempts if each needs one, before topic discovery, edits and
retries. Neither full-context estimate supports that throughput. Failed
or uncertain attempts also retain their reservations.

The helper defaults to unknown. Its explicit context fallback is for review
calculations. Production callers are unchanged. Before using a narrower
bound, verify an enforced provider output cap that includes all hidden
reasoning and completion tokens. Verify input tokenization with the actual
server template and all injected text, and confirm both count and rounding
rules. A character-count heuristic and the documented generic max_tokens
description cannot establish these guarantees. Skip admission whenever the
narrow bound remains unknown.

[Cloudflare pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/)
[Context glossary](https://developers.cloudflare.com/workers-ai/platform/glossary/)
[GPT-OSS 120B](https://developers.cloudflare.com/workers-ai/models/gpt-oss-120b/)
[GPT-OSS 20B](https://developers.cloudflare.com/workers-ai/models/gpt-oss-20b/)
