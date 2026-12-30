# Reads package.lock, which is written in Blood's data syntax, without running Blood.
# Blood writes the lock in one canonical form (drive_core/workspace/lock.blood); this reader
# accepts that syntax in general and refuses anything it does not know.
{ lib }:

let
  inherit (builtins)
    elemAt
    filter
    head
    isList
    isString
    length
    match
    split
    substring
    ;

  tokenPattern = "(\"([^\"\\\\$]|\\\\.|\\$\\$)*\"|//[^\n]*|[A-Za-z_][A-Za-z0-9_]*|[0-9]+|[][{}:,.])";

  tokenize =
    file: text:
    let
      checkGap =
        gap:
        match "[ \t\r\n]*" gap != null
        || throw "${file}: unexpected text ${
          builtins.toJSON (substring 0 40 (lib.trim gap))
        }${lib.optionalString (lib.hasPrefix "\"" (lib.trim gap)) " (a string with a single `$`?)"}";
    in
    lib.concatMap (
      p:
      if isList p then
        [ (head p) ]
      else
        assert checkGap p;
        [ ]
    ) (split tokenPattern text);

  unescape =
    file: quoted:
    let
      body = substring 1 (builtins.stringLength quoted - 2) quoted;
      escapes = {
        "\\\\" = "\\";
        "\\\"" = "\"";
        "\\n" = "\n";
        "\\r" = "\r";
        "\\t" = "\t";
        "$$" = "$";
      };
      piece =
        p:
        if isString p then
          p
        else
          escapes.${head p} or (throw "${file}: unsupported escape ${head p} in ${quoted}");
    in
    lib.concatMapStrings piece (split "(\\\\.|\\$\\$)" body);

  # A recursive-descent parser over the token list. Each rule returns { value; next; }.
  parse =
    file: text:
    let
      tokens = filter (t: substring 0 2 t != "//") (tokenize file text);
      count = length tokens;
      at = i: if i < count then elemAt tokens i else throw "${file}: unexpected end of file";
      expect = i: t: if at i == t then i + 1 else throw "${file}: expected `${t}`, found `${at i}`";
      isName = t: match "[A-Za-z_][A-Za-z0-9_]*" t != null;

      value =
        i:
        let
          t = at i;
        in
        if substring 0 1 t == "\"" then
          {
            value = unescape file t;
            next = i + 1;
          }
        else if t == "[" then
          list (i + 1) [ ]
        else if t == "." && isName (at (i + 1)) then
          {
            value = {
              variant = at (i + 1);
            };
            next = i + 2;
          }
        else if t == "true" || t == "false" then
          {
            value = t == "true";
            next = i + 1;
          }
        else if match "[0-9]+" t != null then
          {
            value = lib.toInt t;
            next = i + 1;
          }
        else if isName t && at (i + 1) == "{" then
          record t (i + 2) { }
        else
          throw "${file}: unexpected `${t}`";

      list =
        i: items:
        if at i == "]" then
          {
            value = items;
            next = i + 1;
          }
        else
          let
            item = value i;
          in
          list (if at item.next == "," then item.next + 1 else item.next) (items ++ [ item.value ]);

      record =
        tag: i: fields:
        if at i == "}" then
          {
            value = {
              record = tag;
              inherit fields;
            };
            next = i + 1;
          }
        else
          let
            name = at i;
            field = value (expect (i + 1) ":");
          in
          if !isName name then
            throw "${file}: expected a field name in ${tag}, found `${name}`"
          else if fields ? ${name} then
            throw "${file}: ${tag} has `${name}` twice"
          else
            record tag (if at field.next == "," then field.next + 1 else field.next) (
              fields // { ${name} = field.value; }
            );

      root = value 0;
    in
    if root.next != count then
      throw "${file}: unexpected `${at root.next}` after the lock"
    else
      root.value;

  # The fields of each record and the type of each field, as in lock.blood.
  types = {
    Lock = {
      schema_version = "int";
      root_digest = "string";
      deps = "deps";
    };
    LockedDep = {
      name = "string";
      url = "string";
      version = "string";
      ref = "string";
      rev = "string";
      commit = "string";
      hash = "string";
      path = "string";
      deps = "strings";
      test_only = "bool";
      caps = "variants";
      allow_ffi = "bool";
      allow_callbacks = "strings";
    };
  };

  isType = {
    int = builtins.isInt;
    string = isString;
    bool = builtins.isBool;
    strings = v: isList v && lib.all isString v;
    variants = v: isList v && lib.all (c: c ? variant) v;
    deps = v: isList v && lib.all (d: d.record or null == "LockedDep") v;
  };

  # The fields of `value`, which must be `tag { .. }` with the fields and types of `types.${tag}`.
  checkRecord =
    file: tag: value:
    let
      fieldType = types.${tag};
      inherit (value) fields;
      bad = lib.findFirst (
        name: !(fieldType ? ${name} && isType.${fieldType.${name}} fields.${name})
      ) null (builtins.attrNames fields);
    in
    if value.record or null != tag then
      throw "${file}: expected `${tag} { .. }`"
    else if bad == null then
      fields
    else if !(fieldType ? ${bad}) then
      throw "${file}: ${tag} has no field `${bad}`"
    else
      throw "${file}: `${bad}` in ${tag} is not ${fieldType.${bad}}";

  isCommit =
    s:
    builtins.stringLength s == 40 && match "[0-9a-f]{40}" s != null
    || builtins.stringLength s == 64 && match "[0-9a-f]{64}" s != null;

  entry =
    file: raw:
    let
      d = {
        url = "";
        version = "";
        ref = "";
        rev = "";
        commit = "";
        path = "";
        deps = [ ];
        test_only = false;
        caps = [ ];
        allow_ffi = false;
        allow_callbacks = [ ];
      }
      // checkRecord file "LockedDep" raw;
      label = "${file}: ${d.name or "an entry"}";
      safeUrl =
        builtins.match "https://[^/@?#]+/[^?#]+" d.url != null
        && !lib.hasInfix "?" d.url
        && !lib.hasInfix "#" d.url
        && !lib.hasInfix " " d.url;
      safePath =
        d.path == ""
        || (
          !(lib.hasPrefix "/" d.path)
          && !(lib.hasInfix "\\" d.path)
          && builtins.match "[A-Za-z]:.*" d.path == null
          && lib.all (part: part != "" && part != "." && part != "..") (lib.splitString "/" d.path)
        );
      safeRef =
        d.ref == ""
        || (
          lib.hasPrefix "refs/" d.ref
          && lib.all (needle: !(lib.hasInfix needle d.ref)) [
            " "
            "\t"
            "\r"
            "\n"
            "\\"
            ".."
            "@{"
            "*"
            "?"
            "["
            ":"
            "^"
            "~"
          ]
        );
      safeName = d.name != "" && !(lib.hasInfix "/" d.name) && !(lib.hasInfix "\\" d.name);
      safeText =
        s:
        !(lib.any (needle: lib.hasInfix needle s) [
          " "
          "\t"
          "\r"
          "\n"
        ]);
    in
    if !(d ? name && d ? hash) then
      throw "${label} needs `name` and `hash`"
    else if !safeName then
      throw "${label}: invalid dependency name"
    else if match "blake3:[0-9a-f]{64}" d.hash == null then
      throw "${label}: `hash` is not blake3: and 64 lower-case hex digits"
    else if d.commit == "" || !isCommit d.commit then
      throw "${label}: `commit` must be a full 40- or 64-character lower-case Git commit"
    else if d.url == "" || !safeUrl then
      throw "${label}: `url` must be an HTTPS Git URL without credentials, query, or fragment"
    else if !safePath then
      throw "${label}: `path` must stay inside the fetched repository"
    else if !safeRef || !safeText d.path || !safeText d.rev || !safeText d.version then
      throw "${label}: invalid revision metadata"
    else
      d
      // {
        rev = if d.rev != "" then d.rev else d.commit;
        caps = map (c: c.variant) d.caps;
      };
in
rec {
  inherit isCommit;

  # The entries of a package.lock, with every field and Blood's defaults filled in.
  read = file: readText (baseNameOf (toString file)) (builtins.readFile file);

  readText =
    name: text:
    let
      checked = checkRecord name "Lock" (parse name text);
      entries = map (entry name) (checked.deps or [ ]);
      names = map (d: d.name) entries;
      rootDigest = checked.root_digest or "";
    in
    if (checked.schema_version or 1) != 1 then
      throw "${name}: schema_version ${toString checked.schema_version} is not supported"
    else if rootDigest != "" && match "blake3:[0-9a-f]{64}" rootDigest == null then
      throw "${name}: root_digest is not blake3: and 64 lower-case hex digits"
    else if builtins.length names != builtins.length (lib.unique names) then
      throw "${name}: duplicate LockedDep name"
    else
      entries;
}
