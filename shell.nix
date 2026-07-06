# shell.nix
{ pkgs ? import <nixpkgs> {} }:

let
  python = pkgs.python311; # or python311 if you prefer
  pyWithDeps = python.withPackages (ps: [ ps.pillow ]);
in
pkgs.mkShell {
  buildInputs = [
    pkgs.libreoffice
    pkgs.poppler-utils
    pyWithDeps
  ];

  shellHook = ''
    export PATH="${pkgs.libreoffice}/bin:$PATH"
  '';
}
