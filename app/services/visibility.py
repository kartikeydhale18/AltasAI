"""Static visibility for inline CSS and simple embedded tag, class and ID rules."""
import re
from collections import defaultdict

import tinycss2


def _declarations(css):
    for item in tinycss2.parse_declaration_list(css, skip_comments=True, skip_whitespace=True):
        if item.type == "declaration" and item.lower_name in {"display", "visibility"}:
            yield item.lower_name, item.important, tinycss2.serialize(item.value).strip().lower()


def remove_hidden(soup, hidden_text):
    # Index simple selectors once instead of traversing the document for each rule.
    rules = defaultdict(list)
    for sheet in soup.find_all("style"):
        if sheet.get("media", "all").strip().lower() not in {"", "all", "screen"}:
            continue
        for rule in tinycss2.parse_stylesheet(sheet.get_text(), skip_comments=True, skip_whitespace=True):
            if rule.type != "qualified-rule":
                continue
            declarations = list(_declarations(rule.content))
            if not declarations:
                continue
            for selector in tinycss2.serialize(rule.prelude).split(","):
                selector = selector.strip()
                if re.fullmatch(r"[.#]?[\w-]+", selector):
                    specificity = {"#": 3, ".": 2}.get(selector[0], 1)
                    rules[selector].append((specificity, rule.source_line, rule.source_column, declarations))

    hidden = []
    for node in soup.find_all(True):
        classes = node.get("class", [])
        if isinstance(classes, str):
            classes = classes.split()
        selectors = [node.name, "#" + node.get("id", ""), *("." + c for c in classes)]
        matches = [rule for selector in selectors for rule in rules.get(selector, ())]
        if node.has_attr("style") and re.search(r"display|visibility|\\", node["style"], re.I):
            matches.append((4, 0, 0, _declarations(node["style"])))
        chosen = {}
        for specificity, line, column, declarations in matches:
            for name, important, value in declarations:
                priority = (important, specificity, line, column)
                if name not in chosen or priority >= chosen[name][0]:
                    chosen[name] = (priority, value)
        if (chosen.get("display", (None, ""))[1] == "none"
                or chosen.get("visibility", (None, ""))[1] in {"hidden", "collapse"}):
            hidden.append(node)
    for node in reversed(hidden):
        hidden_text.append(node.get_text(" ", strip=True))
        node.decompose()
