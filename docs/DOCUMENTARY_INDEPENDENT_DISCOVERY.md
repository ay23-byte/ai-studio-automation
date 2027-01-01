# Documentary independent discovery

The long-form drafting path now augments thin or single-domain research dossiers with bounded independent scholarly discovery. Crossref, DataCite and arXiv need no keys; OpenAlex is optional (`OPENALEX_API_KEY`, available in the standard long-form workflow). Existing curated leads, GDELT, source cache and the model discovery fallback remain in place. Discovery is isolated to documentary script generation.

The adapters return URLs, titles and publisher labels only. In particular, an arXiv result is labeled as a preprint and an index result never substitutes for a retrieved article passage. The existing source audit, numeric checks, claim ledger, authoring and release gates still apply. Provider failures are isolated, keys are never printed, and a single cached discovery batch can be reused across bounded replacement rounds. Publisher-domain diversity uses the same registrable-host calculation as the final research gate. Multiple pages from one host no longer take all the initial fetch slots if diverse alternatives exist.

Set `DOCUMENTARY_INDEPENDENT_DISCOVERY=0` for offline diagnostic test runs; production defaults to enabled. There is no Pexels dependency. This change does not download or alter existing video/music assets, voice synthesis or the publishing policy.

Provider API documentation:
- https://www.crossref.org/documentation/retrieve-metadata/rest-api/
- https://support.datacite.org/docs/how-do-i-query-the-rest-api-and-whats-in-the-response
- https://info.arxiv.org/help/api/basics.html
- https://developers.openalex.org/

Release acceptance remains real 10, 15, 20 and 30 minute renders with retrieved source and claim evidence, natural narration, synchronized relevant visuals, licensed assets, final picture/audio checks and editorial inspection. A discovery result, unit test, or green workflow alone does not establish professional-quality production. For an audited live build, use the existing `make_longform.yml` dispatch with a well-defined topic and semantic review enabled. No new publication or paid service is authorized by this change.

The archival still-image route also tries Smithsonian Open Access after Wikimedia Commons and Openverse fail. Configure the optional `SMITHSONIAN_API_KEY` secret (or local environment variable) through the official developer portal: https://www.si.edu/openaccess/devtools. The adapter rejects records without a usable CC0 **media** file, checks its dimensions and writes the same item-level source sidecar required for archival review. Catalogue metadata alone is not a media licence. A keyless run keeps the existing image routes unchanged; a live Smithsonian asset download was not validated without a key.
