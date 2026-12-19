set pagination off
set confirm off
set debuginfod enabled off
set disable-randomization off
starti
set $active = 0
break *'akashi::heap_marker'
commands
  silent
  set $active = $rdi
  printf "METER marker %ld\n", $active
  continue
end
break *'heap::alloc::impl-Allocator-for-Heap::allocate'
commands
  silent
  if $active
    printf "METER alloc %ld\n", $rsi
  end
  continue
end
break *'heap::alloc::impl-Heaps::reallocate'
commands
  silent
  if $active
    printf "METER resize %ld\n", $rcx
  end
  continue
end
break *'heap::alloc::impl-Allocator-for-Heap::deallocate'
commands
  silent
  if $active
    printf "METER free %ld\n", $rdx
  end
  continue
end
continue
if $_exitcode != 0
  quit 1
end
