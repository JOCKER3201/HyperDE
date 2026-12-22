#!/bin/sh
# Carries the patch series of a component over to the commit its submodule is
# on now (move the submodule first). The series is applied in a separate
# worktree of the submodule's repository with git's three-way merge; every
# applied patch is recorded as a tree object, not a commit, and `export` writes
# the differences between those trees back into patches/<component>/, keeping
# each file's name and description.
#
#   refresh.sh start    <component> [<worktree>]
#   refresh.sh continue <component> [<worktree>]   after resolving a conflict and `git add`
#   refresh.sh export   <component> [<worktree>]
#   refresh.sh abort    <component> [<worktree>]   remove the worktree
#
# <component> names a directory under patches/; its submodule has the same
# path, except dux-qt-runtime (dms/dux-qt-runtime). A DMS plugin's series is
# patches/dms-plugins/<directory>. The worktree defaults to
# ../hyperde-<component, with "/" as "-">-patches next to this repository.

set -eu

me=${0##*/}
repo=$(cd "$(dirname "$0")/.." && pwd)
command=${1:-}
component=${2:-}
if [ -z "$command" ] || [ -z "$component" ]; then
	echo "usage: $me start|continue|export|abort <component> [<worktree>]" >&2
	exit 2
fi
series=$repo/patches/$component
if [ ! -d "$series" ]; then
	echo "$me: there is no patches/$component" >&2
	exit 2
fi
case $component in
	dux-qt-runtime) submodule=$repo/dms/dux-qt-runtime ;;
	*) submodule=$repo/$component ;;
esac
worktree=${3:-$(dirname "$repo")/hyperde-$(printf '%s' "$component" | tr / -)-patches}

# The worktree's private git directory holds the state: the base tree (base),
# one tree per applied patch (trees), their names (applied) and a patch that
# stopped with a conflict (pending).
state_dir() {
	echo "$(git -C "$worktree" rev-parse --absolute-git-dir)/hyperde-refresh"
}

patches() {
	for patch in "$series"/*.patch; do
		[ -e "$patch" ] && echo "$patch"
	done
}

apply_rest() {
	state=$(state_dir)
	done_count=$(wc -l < "$state/applied" | tr -d ' ')
	index=0
	for patch in $(patches); do
		index=$((index + 1))
		[ "$index" -le "$done_count" ] && continue
		# git reports every file it patched; show that only when a patch fails.
		if ! git -C "$worktree" apply --3way --index --whitespace=nowarn "$patch" 2> "$state/apply.log"; then
			cat "$state/apply.log" >&2
			echo "${patch##*/}" > "$state/pending"
			echo "$me: ${patch##*/} conflicts; resolve it in $worktree, \`git add\` the files, then run: $me continue $component" >&2
			exit 1
		fi
		git -C "$worktree" write-tree >> "$state/trees"
		echo "${patch##*/}" >> "$state/applied"
	done
	echo "$me: all $(wc -l < "$state/applied" | tr -d ' ') patches of $component apply; write them back with: $me export $component"
}

case $command in
	start)
		if [ -e "$worktree" ]; then
			echo "$me: $worktree exists; export or abort first" >&2
			exit 1
		fi
		git -C "$submodule" worktree add --quiet --detach "$worktree" HEAD
		state=$(state_dir)
		mkdir -p "$state"
		git -C "$worktree" write-tree > "$state/base"
		: > "$state/trees"
		: > "$state/applied"
		apply_rest
		;;
	continue)
		state=$(state_dir)
		if [ ! -s "$state/pending" ]; then
			echo "$me: no patch of $component is waiting" >&2
			exit 1
		fi
		# Fails while files are still unmerged.
		git -C "$worktree" write-tree >> "$state/trees"
		cat "$state/pending" >> "$state/applied"
		rm -f "$state/pending"
		apply_rest
		;;
	export)
		state=$(state_dir)
		if [ -s "$state/pending" ]; then
			echo "$me: $(cat "$state/pending") still waits; finish it with: $me continue $component" >&2
			exit 1
		fi
		previous=$(cat "$state/base")
		index=0
		while read -r name; do
			index=$((index + 1))
			tree=$(sed -n "${index}p" "$state/trees")
			file=$series/$name
			# The description is what comes before the diff, without a stale
			# diffstat after a "---" line.
			{
				awk '/^diff --git /{exit} /^---$/{skip=1} !skip' "$file"
				git -C "$worktree" diff-tree -p --binary "$previous" "$tree"
			} > "$file.new"
			mv -f "$file.new" "$file"
			previous=$tree
		done < "$state/applied"
		echo "$me: wrote $index patches to patches/$component; remove the worktree with: $me abort $component"
		;;
	abort)
		git -C "$submodule" worktree remove --force "$worktree"
		;;
	*)
		echo "usage: $me start|continue|export|abort <component> [<worktree>]" >&2
		exit 2
		;;
esac
