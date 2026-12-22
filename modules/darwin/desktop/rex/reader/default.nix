{
  python3,
  nodejs,
  importNpmLock,
  runCommand,
  writeShellScript,
  git,
}:
let
  python = python3.withPackages (ps: [
    ps.markdown-it-py
    ps.mdit-py-plugins
    ps.rich
    ps.pygments
    ps.latex2mathml
  ]);
  diagrams = importNpmLock.buildNodeModules {
    inherit nodejs;
    npmRoot = ./mermaid;
    derivationArgs = {
      npmFlags = [ "--ignore-scripts" ];
      postInstall = "cp ${./mermaid/diagram.mjs} $out/diagram.mjs";
    };
  };
  mermaid = writeShellScript "rex-mermaid" ''
    unset NODE_OPTIONS NODE_PATH
    exec ${nodejs}/bin/node --max-old-space-size=128 ${diagrams}/diagram.mjs
  '';
  environment = ''
    export REX_MERMAID=${mermaid}
    export REX_READER_LIB=${../files}
    export PATH="${git}/bin:$PATH"
  '';
  reader = writeShellScript "rex-markdown" ''
    ${environment}
    exec ${python}/bin/python3 -I -B ${./.}/main.py "$@"
  '';
in
runCommand "rex-markdown-reader" { } ''
  ${environment}
  ${python}/bin/python3 -I -B ${./.}/test_reader.py
  ln -s ${reader} "$out"
''
