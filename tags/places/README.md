# Place tags for districts and constituencies

This folder holds the place tags of Torko. Torko reads the debate transcripts of the Lok Sabha, the lower house of the Parliament of India. A place tag is a tag for one district of India or for one Lok Sabha constituency.

The file `results/place_tags.tsv` is the list of place tags. It came from two Wikipedia lists, one of districts and one of constituencies. That work ran one time, and its script and its input files are not kept. The git history holds them.

The [linking step](../linking/README.md) links an entity name to a tag without the decision model when the name equals the name or alias of exactly one tag. So each name and alias here can make an automatic link. A wrong link is worse than no link.

The script `src/torko/enrich/tags/load_tags.py` loads this file into the database table `tags`. It calls no model.

| File | Content |
|---|---|
| `results/place_tags.tsv` | The list of place tags. No program writes this file. |
